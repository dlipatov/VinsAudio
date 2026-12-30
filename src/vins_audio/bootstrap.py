"""Windows entry point. Keep child dispatch ahead of all GUI/audio imports."""

import argparse
import multiprocessing as mp
from pathlib import Path


def main() -> int:
    mp.freeze_support()
    parser = argparse.ArgumentParser(prog="VINS Audio")
    parser.add_argument("--autostart", action="store_true")
    parser.add_argument("--migrate-from", type=Path, metavar="SOURCE_FOLDER")
    parser.add_argument("--self-test", action="store_true", help="Offline CPU and spawn checks")
    parser.add_argument("--gpu", action="store_true", help="Include DirectML in the offline check")
    args = parser.parse_args()
    if args.self_test:
        from vins_audio.diagnostics.selftest import run

        return run(args.gpu)
    import logging
    from tkinter import messagebox

    from vins_audio.config.paths import DATA_DIR, PORTABLE
    from vins_audio.diagnostics.logs import configure_logging
    from vins_audio.windows.tray import SingleInstance, Tray

    try:
        configure_logging("app")
    except OSError as exc:
        hint = (
            "Распакуй portable в папку с правом записи." if PORTABLE else "Проверь права доступа."
        )
        messagebox.showerror(
            "VINS Audio", f"Не удалось записать данные в {DATA_DIR}. {hint}\n{exc}"
        )
        return 1
    instance = SingleInstance(args.autostart)
    try:
        if not instance.owner:
            if args.migrate_from:
                messagebox.showwarning(
                    "VINS Audio", "Перед переносом закрой VINS Audio через трей."
                )
                return 1
            return 0
        if args.migrate_from:
            from vins_audio.config.migrations import migrate

            migrate(args.migrate_from, DATA_DIR)
            return 0
        from vins_audio.ui.window import window

        window(args.autostart, instance, Tray)
        return 0
    except Exception as exc:
        logging.error("startup failed: %s", type(exc).__name__)
        messagebox.showerror("VINS Audio", str(exc))
        return 1
    finally:
        instance.close()
