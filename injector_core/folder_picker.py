"""Ask the desktop running Injector for a directory or file path."""
from pathlib import Path
import subprocess
import sys

from .registry import RegistryError


MACOS_SCRIPT = """
on run argv
    try
        set initialFolder to (POSIX file (item 1 of argv)) as alias
        if (item 2 of argv) is "project" then
            set selectedItem to choose folder with prompt "Injector에서 사용할 폴더를 선택하세요." default location initialFolder
        else if (item 2 of argv) is "run-config" then
            set selectedItem to choose file name with prompt "IntelliJ 실행 구성 XML의 위치를 선택하세요." default name (item 3 of argv) default location initialFolder
        else
            set caption to "Registry 파일을 선택하세요."
            if (item 2 of argv) is "suite" then set caption to "스위트 JSON 파일을 선택하세요."
            set selectedItem to choose file with prompt caption default location initialFolder
        end if
        return POSIX path of selectedItem
    on error messageText number errorNumber
        if errorNumber is -128 then return ""
        error messageText number errorNumber
    end try
end run
"""


def choose_project_folder(initial):
    return _choose_path(initial, "project")


def choose_registry_file(initial):
    return _choose_path(initial, "registry")


def choose_suite_file(initial):
    return _choose_path(initial, "suite")


def choose_run_configuration_file(initial):
    path = Path(initial)
    return _choose_path(path.parent, "run-config", path.name)


def _choose_path(initial, kind, filename=None):
    try:
        start = Path(initial).resolve()
        if kind == "run-config":
            start = next((directory for directory in (start, *start.parents) if directory.is_dir()), Path.home())
        elif kind != "project" and not start.is_dir():
            start = start.parent
        if not start.is_dir():
            start = Path.home()
    except (OSError, ValueError, RuntimeError):
        start = Path.home()

    options = {"capture_output": True, "stdin": subprocess.DEVNULL, "timeout": 300}
    if sys.platform == "win32":
        command = [sys.executable, "-I", str(Path(__file__).with_name("_windows_folder_picker.py")), str(start), kind]
        options["creationflags"] = subprocess.CREATE_NO_WINDOW
    elif sys.platform == "darwin":
        command = ["/usr/bin/osascript", "-e", MACOS_SCRIPT, str(start), kind]
    else:
        raise RegistryError("선택 창은 Windows와 macOS에서 지원합니다. 경로를 직접 입력하세요.")
    if filename is not None:
        command.append(filename)

    try:
        result = subprocess.run(command, **options)
        if result.returncode:
            raise RegistryError("Injector가 실행 중인 컴퓨터에서 선택 창을 열 수 없습니다. 경로를 직접 입력하세요.")
        return result.stdout.decode("utf-8").removesuffix("\r\n").removesuffix("\n") or None
    except subprocess.TimeoutExpired as error:
        raise RegistryError("선택 시간이 초과되었습니다. 다시 선택하거나 경로를 직접 입력하세요.") from error
    except (OSError, UnicodeError) as error:
        raise RegistryError("경로를 선택할 수 없습니다. 경로를 직접 입력하세요.") from error
