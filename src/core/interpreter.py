import os
import shlex

BYTES_PER_KB = 1024
BYTES_PER_MB = 1024 * 1024
MIN_BINARY_OP_ARGS = 2
NO_FLAG_COMMANDS = {"cd", "pwd", "clear", "exit", "echo"}


class CommandInterpreter:
    """Парсер и исполнитель команд UNIX для VFS."""

    def __init__(self, vfs):
        """Инициализация интерпретатора с подключенной VFS."""
        self.vfs = vfs

    def expand_env_vars(self, text: str) -> str:
        """Раскрытие переменных окружения ОС."""
        return os.path.expandvars(text)

    def _tokenize_line(self, command_line: str) -> tuple[list[str], str]:
        """Раскрывает переменные и разбивает командную строку на токены."""
        clean_line = self.expand_env_vars(command_line.strip())
        if not clean_line or clean_line.startswith("#"):
            return [], ""
        try:
            return shlex.split(clean_line), ""
        except ValueError as err:
            return [], f"bash: parse error: {err}"

    def _split_flags_and_args(
        self, tokens: list[str]
    ) -> tuple[list[str], list[str]]:
        """Разделяет токены на флаги и позиционные аргументы."""
        flags = [
            item for item in tokens if item.startswith("-") and len(item) > 1
        ]
        args = [
            item for item in tokens if not item.startswith("-") or item == "-"
        ]
        return flags, args

    def _dispatch_command(
        self,
        cmd_name: str,
        flags: list[str],
        args: list[str],
        raw_args: list[str],
    ) -> tuple[str, bool, bool]:
        """Выполнение распознанной команды."""
        if cmd_name == "exit":
            return "Goodbye!", True, False
        if cmd_name == "clear":
            return "", False, True
        if cmd_name == "pwd":
            return self.vfs.get_pwd(), False, False
        if cmd_name == "echo":
            return " ".join(raw_args), False, False

        handlers = {
            "ls": lambda: self._cmd_ls(flags, args),
            "cd": lambda: self._cmd_cd(args),
            "mv": lambda: self._cmd_mv(args),
            "chown": lambda: self._cmd_chown(args),
        }
        handler = handlers.get(cmd_name)
        if handler:
            return handler(), False, False
        return f"bash: {cmd_name}: command not found", False, False

    def execute(self, command_line: str) -> tuple[str, bool, bool]:
        """Парсинг командной строки, флагов и аргументов."""
        parts, parse_err = self._tokenize_line(command_line)
        if parse_err:
            return parse_err, False, False
        if not parts:
            return "", False, False

        cmd_name = parts[0]
        remaining = parts[1:]
        flags, args = self._split_flags_and_args(remaining)

        if flags and cmd_name in NO_FLAG_COMMANDS:
            flag_name = flags[0][1:]
            msg = f"bash: {cmd_name}: invalid option -- '{flag_name}'"
            return msg, False, False

        return self._dispatch_command(cmd_name, flags, args, remaining)

    def _parse_ls_flags(
        self, flags_list: list[str]
    ) -> tuple[bool, bool, bool, str | None]:
        """Парсит флаги ls. Возвращает (has_l, has_a, has_h, invalid_flag)."""
        has_l, has_a, has_h = False, False, False
        valid_flags = {"l", "a", "h"}

        for flag in flags_list:
            for char in flag[1:]:
                if char not in valid_flags:
                    return False, False, False, char
                has_l = has_l or (char == "l")
                has_a = has_a or (char == "a")
                has_h = has_h or (char == "h")
        return has_l, has_a, has_h, None

    def _collect_ls_items(self, target_node, has_a: bool) -> list[tuple]:
        """Собирает элементы директории для вывода ls."""
        items = []
        if has_a:
            dot_sz = self.vfs.calculate_node_size(target_node)
            parent = target_node.parent or target_node
            dotdot_sz = self.vfs.calculate_node_size(parent)
            items.extend([
                (".", True, "root", dot_sz),
                ("..", True, "root", dotdot_sz),
            ])

        for name, node in target_node.children.items():
            sz = self.vfs.calculate_node_size(node)
            items.append((name, node.is_dir, node.owner, sz))
        return items

    def _cmd_ls(self, flags: list[str], args: list[str]) -> str:
        """Реализация команды ls с поддержкой флагов и путей VFS."""
        has_l, has_a, has_h, invalid_char = self._parse_ls_flags(flags)
        if invalid_char:
            return f"ls: invalid option -- '{invalid_char}'"

        target_path = args[0] if args else ""
        target_node = self.vfs.resolve_path(target_path)

        if not target_node:
            return (
                f"ls: cannot access '{target_path}': "
                "No such file or directory"
            )
        if not target_node.is_dir:
            return target_node.name

        items = self._collect_ls_items(target_node, has_a)
        if not items:
            return ""
        if has_l:
            return self._format_ls_long(items, has_h)
        return "  ".join(item[0] for item in items)

    def _format_size(self, raw_size: int, has_h: bool) -> str:
        """Форматирует размер файла в человекочитаемый или байтовый вид."""
        if not has_h:
            return str(raw_size)
        if raw_size >= BYTES_PER_MB:
            return f"{raw_size / BYTES_PER_MB:.1f}M"
        if raw_size >= BYTES_PER_KB:
            return f"{raw_size / BYTES_PER_KB:.1f}K"
        return f"{raw_size}B"

    def _format_ls_long(self, items: list[tuple], has_h: bool) -> str:
        """Форматирует вывод ls -l."""
        lines = []
        for name, is_dir, owner, raw_size in items:
            pfx = "drwxr-xr-x" if is_dir else "-rw-r--r--"
            sz = self._format_size(raw_size, has_h)
            lines.append(f"{pfx}  {owner}  {sz}  {name}")
        return "\n".join(lines)

    def _cmd_cd(self, args: list[str]) -> str:
        """Перемещение cd по VFS."""
        if not args:
            self.vfs.current_node = self.vfs.root
            return ""

        target_path = args[0]
        target_node = self.vfs.resolve_path(target_path)

        if not target_node:
            return f"bash: cd: {target_path}: No such file or directory"
        if not target_node.is_dir:
            return f"bash: cd: {target_path}: Not a directory"

        self.vfs.current_node = target_node
        return ""

    def _cmd_mv(self, args: list[str]) -> str:
        """Перемещение/переименование узлов VFS."""
        if len(args) < MIN_BINARY_OP_ARGS:
            return "mv: missing file operand"

        src_path, dest_path = args[0], args[1]
        src_node = self.vfs.resolve_path(src_path)

        if not src_node:
            return (
                f"mv: cannot stat '{src_path}': No such file or directory"
            )
        if src_node == self.vfs.root:
            return "mv: cannot move root directory"

        dest_node = self.vfs.resolve_path(dest_path)
        if src_node.parent:
            src_node.parent.children.pop(src_node.name, None)

        if dest_node and dest_node.is_dir:
            dest_node.children[src_node.name] = src_node
            src_node.parent = dest_node
        else:
            src_node.name = dest_path
            self.vfs.current_node.children[dest_path] = src_node
            src_node.parent = self.vfs.current_node

        return f"Moved/Renamed '{src_path}' -> '{dest_path}'"

    def _cmd_chown(self, args: list[str]) -> str:
        """Смена владельца файла/папки VFS."""
        if len(args) < MIN_BINARY_OP_ARGS:
            return "chown: missing operand"

        new_owner, target_path = args[0], args[1]
        target_node = self.vfs.resolve_path(target_path)

        if not target_node:
            return f"chown: cannot access '{target_path}': No such file"

        old_owner = target_node.owner
        target_node.owner = new_owner
        return (
            f"Changed owner of '{target_path}': "
            f"{old_owner} -> {new_owner}"
        )