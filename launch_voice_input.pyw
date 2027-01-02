"""Launch the desktop app from Windows without a console."""

import sys

if __name__ == "__main__":
    if getattr(sys, "frozen", False):
        import velopack

        from voice_input.windows.portable import unregister_autostart

        velopack.App().set_auto_apply_on_startup(False).on_before_uninstall_fast_callback(
            unregister_autostart
        ).run()

    from voice_input.__main__ import main

    raise SystemExit(main())
