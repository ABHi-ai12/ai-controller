"""Tkinter voice-and-command desktop bar for AIController.exe."""

from __future__ import annotations

import subprocess
import sys
import threading
import tkinter as tk
from tkinter import messagebox, scrolledtext

from ai_controller.cli import run_command_text
from ai_controller.safety import SafetyGate

_SPEECH_PS = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine
$rec.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
$rec.SetInputToDefaultAudioDevice()
$result = $rec.Recognize([TimeSpan]::FromSeconds(8))
if ($null -ne $result -and $result.Text) {
    [Console]::Out.Write($result.Text)
}
"""


def _listen_once_windows() -> str:
    """Capture one spoken command using Windows built-in System.Speech."""
    # ponytail: uses Windows System.Speech via powershell so zero extra audio wheels are needed;
    # upgrade path is local Whisper/sounddevice if offline Hindi/Hinglish dictation in-app is desired.
    startupinfo = None
    creationflags = 0
    if sys.platform == "win32":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", _SPEECH_PS],
        capture_output=True,
        text=True,
        timeout=15,
        creationflags=creationflags,
        startupinfo=startupinfo,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "Microphone / System.Speech unavailable.")
    return proc.stdout.strip()


class AIControllerApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("AI Controller (Windows-MCP + Freefall)")
        self.root.geometry("680x360")
        self.root.configure(bg="#0f172a")
        self.root.attributes("-topmost", True)

        self.gate = SafetyGate(dry_run=False)
        self.gate.kill_switch.start()
        self._desktop = None
        self._busy = False

        self.dry_run_var = tk.BooleanVar(value=False)
        self.topmost_var = tk.BooleanVar(value=True)
        self.auto_run_voice_var = tk.BooleanVar(value=True)

        self._build_ui()
        self._poll_killswitch()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self) -> None:
        pad = {"padx": 10, "pady": 6}

        header = tk.Frame(self.root, bg="#0f172a")
        header.pack(fill="x", **pad)
        tk.Label(
            header,
            text="AI Controller",
            fg="#f8fafc",
            bg="#0f172a",
            font=("Segoe UI", 13, "bold"),
        ).pack(side="left")

        self.status_lbl = tk.Label(
            header,
            text="READY (Esc×2 = Emergency Stop)",
            fg="#4ade80",
            bg="#0f172a",
            font=("Segoe UI", 9, "bold"),
        )
        self.status_lbl.pack(side="right")

        entry_row = tk.Frame(self.root, bg="#0f172a")
        entry_row.pack(fill="x", padx=10, pady=4)

        self.cmd_var = tk.StringVar()
        self.cmd_entry = tk.Entry(
            entry_row,
            textvariable=self.cmd_var,
            bg="#1e293b",
            fg="#f8fafc",
            insertbackground="#f8fafc",
            font=("Segoe UI", 11),
            relief="flat",
        )
        self.cmd_entry.pack(side="left", fill="x", expand=True, ipady=7, padx=(0, 6))
        self.cmd_entry.bind("<Return>", lambda _e: self.run_current_command())
        self.cmd_entry.focus_set()

        self.run_btn = tk.Button(
            entry_row,
            text="Run",
            command=self.run_current_command,
            bg="#2563eb",
            fg="#ffffff",
            activebackground="#1d4ed8",
            relief="flat",
            padx=14,
            pady=6,
            font=("Segoe UI", 10, "bold"),
        )
        self.run_btn.pack(side="left", padx=(0, 6))

        self.mic_btn = tk.Button(
            entry_row,
            text="Speak",
            command=self.listen_command,
            bg="#059669",
            fg="#ffffff",
            activebackground="#047857",
            relief="flat",
            padx=12,
            pady=6,
            font=("Segoe UI", 10, "bold"),
        )
        self.mic_btn.pack(side="left", padx=(0, 6))

        tk.Button(
            entry_row,
            text="Win+H",
            command=self.trigger_win_h,
            bg="#475569",
            fg="#ffffff",
            relief="flat",
            padx=10,
            pady=6,
            font=("Segoe UI", 9, "bold"),
        ).pack(side="left")

        ctrl_row = tk.Frame(self.root, bg="#0f172a")
        ctrl_row.pack(fill="x", padx=10, pady=4)

        tk.Checkbutton(
            ctrl_row,
            text="Dry-Run (Preview Only)",
            variable=self.dry_run_var,
            command=self._sync_flags,
            bg="#0f172a",
            fg="#cbd5e1",
            selectcolor="#1e293b",
            activebackground="#0f172a",
            activeforeground="#f8fafc",
        ).pack(side="left", padx=(0, 12))

        tk.Checkbutton(
            ctrl_row,
            text="Always on Top",
            variable=self.topmost_var,
            command=lambda: self.root.attributes("-topmost", self.topmost_var.get()),
            bg="#0f172a",
            fg="#cbd5e1",
            selectcolor="#1e293b",
            activebackground="#0f172a",
            activeforeground="#f8fafc",
        ).pack(side="left", padx=(0, 12))

        tk.Checkbutton(
            ctrl_row,
            text="Auto-Run Speech",
            variable=self.auto_run_voice_var,
            bg="#0f172a",
            fg="#cbd5e1",
            selectcolor="#1e293b",
            activebackground="#0f172a",
            activeforeground="#f8fafc",
        ).pack(side="left")

        self.stop_btn = tk.Button(
            ctrl_row,
            text="STOP / Reset",
            command=self.toggle_stop,
            bg="#dc2626",
            fg="#ffffff",
            relief="flat",
            padx=10,
            pady=3,
            font=("Segoe UI", 9, "bold"),
        )
        self.stop_btn.pack(side="right")

        quick_row = tk.Frame(self.root, bg="#0f172a")
        quick_row.pack(fill="x", padx=10, pady=2)
        for label, cmd in (
            ("Notepad", "open notepad"),
            ("WhatsApp", "open whatsapp"),
            ("Chrome", "open chrome"),
            ("Scroll Down", "scroll down 4"),
            ("Next Tab", "next tab"),
        ):
            tk.Button(
                quick_row,
                text=label,
                command=lambda c=cmd: self._run_preset(c),
                bg="#1e293b",
                fg="#e2e8f0",
                relief="flat",
                padx=8,
                pady=3,
                font=("Segoe UI", 8),
            ).pack(side="left", padx=(0, 6))

        self.log = scrolledtext.ScrolledText(
            self.root,
            bg="#020617",
            fg="#cbd5e1",
            font=("Consolas", 9),
            relief="flat",
            height=11,
            state="disabled",
        )
        self.log.pack(fill="both", expand=True, padx=10, pady=(6, 10))
        self._append(
            "Examples: 'open notepad and type hello', 'whatsapp kholo', 'scroll down 5', 'press ctrl+c'.\n"
            "Tip: Click 'Win+H' for Hindi/Hinglish voice typing, or 'Speak' for English mic command."
        )

    def _append(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _sync_flags(self) -> None:
        self.gate.dry_run = self.dry_run_var.get()

    def _poll_killswitch(self) -> None:
        if self.gate.kill_switch.stopped:
            self.status_lbl.configure(text="STOPPED (Click Reset)", fg="#f87171")
            self.stop_btn.configure(text="Reset KillSwitch", bg="#ca8a04")
        else:
            mode = "DRY-RUN" if self.gate.dry_run else "READY (Esc×2 = Stop)"
            color = "#fbbf24" if self.gate.dry_run else "#4ade80"
            self.status_lbl.configure(text=mode, fg=color)
            self.stop_btn.configure(text="STOP (KillSwitch)", bg="#dc2626")
        self.root.after(250, self._poll_killswitch)

    def toggle_stop(self) -> None:
        if self.gate.kill_switch.stopped:
            self.gate.kill_switch.reset()
            self._append("KillSwitch reset — ready.")
        else:
            self.gate.kill_switch.trigger("Stop button clicked")
            self._append("KillSwitch activated!")

    def trigger_win_h(self) -> None:
        self.cmd_entry.focus_set()
        try:
            from windows_mcp.desktop.service import Desktop

            if self._desktop is None:
                self._desktop = Desktop()
            self._desktop.shortcut("win+h")
            self._append("Opened Windows Voice Typing (Win+H) — speak into the box, then press Enter.")
        except Exception as exc:
            self._append(f"Win+H error: {exc}")

    def _run_preset(self, cmd: str) -> None:
        self.cmd_var.set(cmd)
        self.run_current_command()

    def _confirm_dialog(self, prompt: str) -> bool:
        result = {"ok": False}
        done = threading.Event()

        def ask() -> None:
            result["ok"] = messagebox.askyesno("Confirm Sensitive Action", prompt, parent=self.root)
            done.set()

        self.root.after(0, ask)
        done.wait()
        return result["ok"]

    def run_current_command(self) -> None:
        text = self.cmd_var.get().strip()
        if not text or self._busy:
            return
        self._busy = True
        self._sync_flags()
        self.run_btn.configure(state="disabled")
        self._append(f"> {text}")

        def worker() -> None:
            try:
                if self._desktop is None:
                    from windows_mcp.desktop.service import Desktop

                    self._desktop = Desktop()
                lines = run_command_text(
                    text,
                    gate=self.gate,
                    desktop=self._desktop,
                    confirm_cb=self._confirm_dialog,
                )
                for line in lines:
                    self.root.after(0, lambda l=line: self._append(f"  {l}"))
            except Exception as exc:
                self.root.after(0, lambda e=exc: self._append(f"  [Blocked/Error] {e}"))
            finally:
                self._busy = False
                self.root.after(0, lambda: self.run_btn.configure(state="normal"))

        threading.Thread(target=worker, daemon=True).start()

    def listen_command(self) -> None:
        if self._busy:
            return
        self.mic_btn.configure(state="disabled", text="Listening...")
        self._append("Listening (up to 8s)...")

        def worker() -> None:
            try:
                heard = _listen_once_windows()
                if not heard:
                    self.root.after(0, lambda: self._append("  (No speech detected)"))
                    return

                def apply() -> None:
                    self.cmd_var.set(heard)
                    self._append(f"  Heard: {heard}")
                    if self.auto_run_voice_var.get():
                        self.run_current_command()

                self.root.after(0, apply)
            except Exception as exc:
                self.root.after(0, lambda e=exc: self._append(f"  Mic error: {e}"))
            finally:
                self.root.after(0, lambda: self.mic_btn.configure(state="normal", text="Speak"))

        threading.Thread(target=worker, daemon=True).start()

    def _on_close(self) -> None:
        self.gate.kill_switch.stop()
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    AIControllerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
