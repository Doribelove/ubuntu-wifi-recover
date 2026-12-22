"""Capture the demo state on an isolated Xvfb display using ImageMagick."""

import subprocess
import tkinter as tk
from pathlib import Path

from wifi_recover.gui import App

from .test_gui import demo_state


def main():
    root = tk.Tk()
    root.geometry("+10+10")
    app = App(root, backend=lambda *args: (demo_state(), ""))
    output = Path("dist/preview.png")
    output.parent.mkdir(exist_ok=True)

    def capture():
        if app.busy:
            root.after(100, capture)
            return
        root.update_idletasks()
        subprocess.run(
            ["import", "-window", str(root.winfo_id()), str(output)], check=True, timeout=8
        )
        app.close()

    root.after(350, capture)
    root.after(10000, root.quit)
    root.mainloop()
    if not output.is_file():
        raise RuntimeError("Preview capture failed")


if __name__ == "__main__":
    main()
