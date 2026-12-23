"""Apollo in-app GitHub updater UI backed by signed release packages.

Only an explicit button click may install/restart the application. An LLM tool
is not allowed to launch a core update or silently trust new signing keys.
"""
from pathlib import Path
from apollo_update import UpdateService
from apollo_github_updates import latest_release, download_release_asset


class Module:
    def __init__(self, context=None):
        self.context = context or {}
        self.base = Path(self.context.get("base_dir", ".")).resolve()
        self.service = UpdateService(self.base)

    def tools(self):
        return [
            {"name": "update_status", "description": "Read Apollo update settings/status.",
             "parameters": {"type": "object", "properties": {}}},
            {"name": "configure_update_source",
             "description": "Choose the update transport and release channel. Does not install an update.",
             "parameters": {"type": "object", "properties": {
                 "source": {"type": "string", "enum": ["github", "server"]},
                 "server_url": {"type": "string"},
                 "channel": {"type": "string", "enum": ["stable", "beta", "development", "pinned"]},
                 "auto_check": {"type": "boolean"},
             }}},
            {"name": "check_for_updates",
             "description": "Check if a newer signed Apollo release is offered.",
             "parameters": {"type": "object", "properties": {}}},
        ]

    def run(self, action, arguments):
        arguments = arguments or {}
        if action == "update_status":
            return self.service.status()
        if action == "configure_update_source":
            return self.service.configure(
                server_url=arguments.get("server_url"),
                source=arguments.get("source"),
                channel=arguments.get("channel"),
                auto_check=arguments.get("auto_check") if "auto_check" in arguments else None,
                device_name=arguments.get("device_name"),
            )
        if action == "check_for_updates":
            if (self.base.parent / ".git").exists() or (self.base / ".git").exists():
                from apollo_git_source_update import run_update
                messages = []
                checkout = self.base.parent if (self.base.parent / ".git").exists() else self.base
                exit_code = run_update(checkout, check_remote=True, repair_recovery=True, emit=messages.append)
                return {"ok": exit_code == 0, "mode": "git-main",
                        "available": exit_code == 0 and any("[AVAILABLE]" in item for item in messages),
                        "error": None if exit_code == 0 else "\n".join(messages[-8:]),
                        "details": messages[-16:]}
            return self.service.check_for_updates()
        if action in {"install_staged_update", "import_update_public_key", "stage_update"}:
            raise PermissionError("Installing, trusting and staging updates requires direct user interaction in Update Manager.")
        raise KeyError(action)

    def self_test(self):
        data = self.service.status()
        assert data["settings"]["source"] in {"github", "server"}
        return "Apollo update service and trust state ready"

    def build_ui(self, parent=None, ui_context=None):
        import hashlib
        import json
        import os
        import subprocess
        import threading
        from PySide6.QtGui import QTextCursor
        from PySide6.QtCore import QObject, Signal, QTimer, QProcess, QProcessEnvironment
        from PySide6.QtWidgets import (
            QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QComboBox,
            QPushButton, QCheckBox, QPlainTextEdit, QFileDialog, QMessageBox,
            QProgressBar,
        )

        page = QWidget(parent)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(11)
        title = QLabel("Apollo Updates")
        title.setStyleSheet("font-size:22px;font-weight:700;")
        layout.addWidget(title)
        note = QLabel("Secure code updates without redownloading voice models or replacing saved projects.")
        note.setWordWrap(True)
        layout.addWidget(note)

        advanced_toggle = QPushButton("Advanced options ▸")
        advanced_panel = QWidget()
        advanced_layout = QVBoxLayout(advanced_panel)
        advanced_panel.setVisible(False)

        status = QLabel()
        status.setWordWrap(True)
        status.setObjectName("updateStatus")
        status.setStyleSheet("padding:12px;border:1px solid #17675d;"
                             "border-radius:10px;background:#0b282a;font-weight:600;")
        layout.addWidget(status)

        source = QComboBox()
        source.addItem("GitHub Releases (recommended)", "github")
        source.addItem("Local signed update server", "server")
        server = QLineEdit()
        server.setPlaceholderText("https://your-local-update-server/")
        channel = QComboBox()
        channel.addItems(["stable", "beta", "development", "pinned"])
        auto_check = QCheckBox("Check for updates when Update Centre opens")

        def configuration_row(label_text, widget):
            row = QHBoxLayout()
            label = QLabel(label_text)
            label.setMinimumWidth(105)
            row.addWidget(label)
            row.addWidget(widget, 1)
            advanced_layout.addLayout(row)

        configuration_row("Update source", source)
        configuration_row("Server URL", server)
        advanced_layout.addWidget(auto_check)
        # Owner-only credential entry. Never expose this as a model-callable tool,
        # save it in Apollo settings, or print its contents to the activity log.
        github_token = QLineEdit()
        github_token.setObjectName("githubTokenInput")
        github_token.setEchoMode(QLineEdit.EchoMode.Password)
        github_token.setPlaceholderText("Paste GitHub PAT (optional for public repositories)")
        github_token.setMaxLength(1024)
        token_button = QPushButton("Connect GitHub token securely")
        token_help = QLabel(
            "Public Apollo updates work without a token. For authenticated Git access, "
            "a verified token is saved in Windows Credential Manager, never in Apollo files."
        )
        token_help.setWordWrap(True)
        advanced_layout.addWidget(QLabel("GitHub account (optional)"))
        advanced_layout.addWidget(github_token)
        advanced_layout.addWidget(token_button)
        advanced_layout.addWidget(token_help)
        source.currentIndexChanged.connect(
            lambda _: server.setEnabled(source.currentData() == "server")
        )

        channel_row = QHBoxLayout()
        channel_label = QLabel("Release channel")
        channel_label.setToolTip("Stable is recommended for daily use; Beta includes experimental features.")
        channel.setToolTip("Select stable or signed beta updates.")
        channel_row.addWidget(channel_label)
        channel_row.addWidget(channel, 1)
        layout.addLayout(channel_row)

        actions = QVBoxLayout()
        combined_btn = QPushButton("Update Apollo")
        combined_btn.setMinimumHeight(44)
        combined_btn.setObjectName("primaryAction")
        combined_btn.setToolTip("Check, download, verify and install a newer signed release.")
        actions.addWidget(combined_btn)
        git_btn = QPushButton("Update from Git (main)")
        git_btn.setMinimumHeight(44)
        actions.addWidget(git_btn)
        layout.addLayout(actions)

        save_btn = QPushButton("Save update settings")
        check_btn = QPushButton("Check for updates only")
        stage_btn = QPushButton("Download & Verify")
        install_btn = QPushButton("Install staged update")
        advanced_actions = QHBoxLayout()
        for control in (save_btn, stage_btn, install_btn):
            advanced_actions.addWidget(control)
        check_btn.setText("Check only")
        check_btn.setMinimumHeight(44)
        actions.insertWidget(1, check_btn)
        advanced_layout.addLayout(advanced_actions)

        trust_row = QHBoxLayout()
        trust_github_btn = QPushButton("Trust GitHub Signing Key (one-time)")
        trust_local_btn = QPushButton("Import Public Key File")
        trust_row.addWidget(trust_github_btn)
        trust_row.addWidget(trust_local_btn)
        advanced_layout.addLayout(trust_row)

        progress = QLabel("No update operation running.")
        progress.setWordWrap(True)
        progress.setAccessibleName("Update activity and error status")
        progress.setObjectName("updateActivity")
        layout.addWidget(progress)
        progress_bar = QProgressBar()
        progress_bar.setRange(0, 100)
        progress_bar.setValue(0)
        progress_bar.setFormat("%p% downloaded")
        progress_bar.setAccessibleName("Update progress")
        progress_bar.setObjectName("updateProgressBar")
        progress_bar.hide()
        layout.addWidget(progress_bar)
        restart_btn = QPushButton("Restart Apollo now")
        restart_btn.setObjectName("gitRestartNow")
        restart_btn.hide()
        layout.addWidget(restart_btn)
        advanced_toggle.setToolTip("Settings, signing-key setup and diagnostic information.")
        layout.addWidget(advanced_toggle)
        # Verified external backups are mandatory for Git source updates.
        backup_note = QLabel(
            "Git main: first back up all private files OUTSIDE Git with SHA256. "
            "After the update, restore only missing private files and NEVER "
            "overwrite existing files. Backups are local and UNENCRYPTED."
        )
        backup_note.setObjectName("gitBackupSafetyNote")
        backup_note.setWordWrap(True)
        advanced_layout.addWidget(backup_note)
        backup_preview_btn = QPushButton("Preview backup and recovery blockers")
        backup_preview_btn.setObjectName("gitBackupPreview")
        restore_missing_btn = QPushButton("Restore missing private files...")
        restore_missing_btn.setObjectName("gitRestoreMissing")
        backup_row = QHBoxLayout()
        backup_row.addWidget(backup_preview_btn)
        backup_row.addWidget(restore_missing_btn)
        advanced_layout.addLayout(backup_row)
        advanced_layout.addWidget(QLabel("Update details and diagnostics"))
        output = QPlainTextEdit()
        output.setReadOnly(True)
        output.setMinimumHeight(180)
        advanced_layout.addWidget(output, 1)
        layout.addWidget(advanced_panel, 1)
        layout.addStretch()

        def toggle_advanced():
            visible = not advanced_panel.isVisible()
            advanced_panel.setVisible(visible)
            advanced_toggle.setText("Advanced options ▾" if visible else "Advanced options ▸")

        advanced_toggle.clicked.connect(toggle_advanced)

        class UpdateSignals(QObject):
            finished = Signal(str, object)
            failed = Signal(str, str)
            progress = Signal(str)
            transferred = Signal(int, int)

        signals = UpdateSignals(page)
        state = {"busy": False}
        controls = (git_btn, save_btn, check_btn, stage_btn, install_btn,
                    combined_btn, trust_github_btn, trust_local_btn, token_button,
                    backup_preview_btn, restore_missing_btn, restart_btn)
        window = (ui_context or {}).get("apollo_window") if isinstance(ui_context, dict) else None

        def pretty(data):
            output.setPlainText(json.dumps(data, indent=2, default=str))

        def is_git_checkout():
            return (self.base.parent / ".git").exists() or (self.base / ".git").exists()

        def refresh():
            info = self.service.status()
            settings = info["settings"]
            ix = source.findData(settings.get("source", "github"))
            source.setCurrentIndex(max(0, ix))
            server.setText(str(settings.get("server_url", "")))
            channel.setCurrentText(str(settings.get("channel", "stable")))
            auto_check.setChecked(bool(settings.get("auto_check", False)))
            git_checkout = is_git_checkout()
            combined_btn.setText("Update & restart (Git main)" if git_checkout else "Update Apollo (Signed)")
            check_btn.setText("Check Git main" if git_checkout else "Check signed releases")
            combined_btn.setToolTip(
                "Safely fast-forward origin/main without touching runtime data."
                if git_checkout else
                "Requires a published, verified signed release and trusted key."
            )
            git_btn.setVisible(not git_checkout)  # Combined button uses exactly the same Git path.
            git_btn.setText("Update from Git (main)" if git_checkout
                            else "Install Git source (no release)")
            git_btn.setToolTip(
                "Fast-forward this checkout from origin/main without a signed release."
                if git_checkout else
                "Download a separate Git-connected Apollo next to the existing ZIP installation."
            )
            status.setText(
                f"Installed: Apollo {info['current_version']}\n"
                f"Update mode: {'Git source checkout' if git_checkout else 'Signed release'}\n"
                f"Release source: {'GitHub Releases' if settings.get('source') == 'github' else 'Local server'}"
                f"  •  Signing: {'not needed for Git main' if git_checkout else ('Trusted key' if info['trusted_key'] else 'Setup needed')}"
            )
            latest = info.get("last_install")
            if latest and latest.get("ok") is False:
                progress.setText(
                    "Previous update failed. Review the logs under Advanced options."
                )
            pretty(info)

        def save():
            try:
                result = self.service.configure(
                    source=source.currentData(), server_url=server.text().strip(),
                    channel=channel.currentText(), auto_check=auto_check.isChecked()
                )
                refresh()
                pretty(result)
            except Exception as exc:
                QMessageBox.warning(page, "Update settings", str(exc))

        def set_busy(yes):
            state["busy"] = bool(yes)
            for btn in controls:
                btn.setEnabled(not yes)
            github_token.setEnabled(not yes)
            channel.setEnabled(not yes)
            source.setEnabled(not yes)
            server.setEnabled(not yes and source.currentData() == "server")

        def run_async(kind):
            if state["busy"]:
                return
            # Save UI settings before the request so it checks the selected channel.
            if kind in {"check", "stage", "combined", "key"}:
                try:
                    self.service.configure(
                        source=source.currentData(), server_url=server.text().strip(),
                        channel=channel.currentText(), auto_check=auto_check.isChecked()
                    )
                except Exception as exc:
                    QMessageBox.warning(page, "Update settings", str(exc))
                    return
            set_busy(True)
            progress_bar.setRange(0, 100)
            progress_bar.setFormat("%p% downloaded")
            progress_bar.setValue(0)
            progress_bar.setVisible(kind in {"stage", "combined"})
            progress.setText("Checking signed releases..." if kind == "check"
                             else "Preparing a verified Apollo update...")

            def report(amount, total):
                signals.transferred.emit(int(amount), int(total))
                if total:
                    signals.progress.emit(
                        f"Downloaded {amount / 1048576:.1f} / {total / 1048576:.1f} MiB"
                    )
                else:
                    signals.progress.emit(f"Downloaded {amount / 1048576:.1f} MiB")

            def background():
                try:
                    if kind == "check":
                        result = self.service.check_for_updates()
                    elif kind in {"stage", "combined"}:
                        result = self.service.stage_update(progress=report)
                    elif kind == "key":
                        current = self.service.settings()
                        if current["source"] != "github":
                            raise ValueError("Select GitHub Releases as the update source.")
                        candidate = latest_release(current["channel"])
                        if not candidate or not candidate.get("key_url"):
                            raise ValueError("No GitHub Release signing key asset has been published for this channel.")
                        dest = self.service.download_dir / "github_release_public.pem"
                        download_release_asset(candidate["key_url"], dest, max_bytes=65536)
                        from cryptography.hazmat.primitives.serialization import load_pem_public_key
                        data = dest.read_bytes()
                        key = load_pem_public_key(data)
                        if key.__class__.__name__ != "Ed25519PublicKey":
                            # Algorithm verification is also enforced by signature verification.
                            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
                            if not isinstance(key, Ed25519PublicKey):
                                raise ValueError("Expected an Ed25519 release-signing public key.")
                        result = {"key_path": str(dest), "fingerprint": hashlib.sha256(data).hexdigest()}
                    else:
                        raise ValueError("Unknown updater operation.")
                    signals.finished.emit(kind, result)
                except Exception as exc:
                    signals.failed.emit(kind, f"{type(exc).__name__}: {exc}")

            threading.Thread(target=background, name="ApolloReleaseUpdate", daemon=True).start()

        def connect_github_token():
            if state["busy"]:
                return
            from apollo_github_auth import vault_ready, connect_token
            status = vault_ready()
            if not status["ready"]:
                QMessageBox.warning(page, "GitHub connection", status["reason"])
                return
            value = github_token.text()
            # No token persists in the widget, log, settings, or callbacks
            # after this single explicitly confirmed verification operation.
            if not value:
                QMessageBox.warning(page, "GitHub connection", "Paste your GitHub token first.")
                return
            if QMessageBox.question(
                page, "Save GitHub credential",
                "Verify this token directly with GitHub and save it in the "
                "Windows Credential Manager for Git HTTPS access? This can "
                "replace a GitHub credential previously stored for this account. "
                "Do not use a token with permissions Apollo does not need.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            ) != QMessageBox.Yes:
                github_token.clear()
                return
            github_token.clear()
            set_busy(True)
            progress.setText("Testing GitHub connection securely...")
            def worker():
                try:
                    signals.finished.emit("github-token", connect_token(value))
                except Exception as exc:
                    signals.failed.emit("github-token", f"{type(exc).__name__}: {exc}")
            threading.Thread(target=worker, name="ApolloGitHubConnect", daemon=True).start()

        def launch_installer():
            result = self.service.launch_installer(restart=True)
            pretty(result)
            if result.get("ok"):
                progress.setText(
                    "Installer launched. Closing Apollo to permit the update and restart. "
                    "Result log: " + str(result.get("installer_log") or "not available")
                )
                if window is not None:
                    QTimer.singleShot(150, window.close)
                else:
                    QMessageBox.information(page, "Close Apollo",
                                            "Close Apollo now so the external installer can finish and restart it.")
            else:
                progress.setText("Installer could not start: " + result.get("error", "Unknown error"))

        def finished(kind, result):
            set_busy(False)
            progress_bar.setVisible(False)
            pretty(result)
            if kind == "backup-preview":
                progress.setText(
                    "Backup preview: " + str(result["private_files"]) +
                    " private file(s), " + f'{result["estimated_bytes"] / (1024 ** 3):.2f}' +
                    " GiB. Destination: " + result["backup_parent"] +
                    ". Recoverable old launchers: " +
                    (", ".join(result["recovery_files"]) or "none") +
                    ". Other code blockers: " + str(result["blocked_code_count"])
                )
                advanced_panel.setVisible(True)
                return
            if kind == "backup-restore":
                progress.setText(
                    str(result["restored"]) + " missing private file(s) restored; " +
                    str(result["unchanged"]) + " existing file(s) untouched."
                )
                return
            if kind == "github-token":
                progress.setText("GitHub connected as " + result["account"] +
                                 ". Credential stored in Windows Credential Manager.")
                token_help.setText("Connected: " + result["account"] +
                    ". Public source updates still require no token.")
                # Continue the owner's setup workflow, never silently overwrite
                # an existing ZIP or install unapproved code.
                if is_git_checkout():
                    git_update(check_remote=True)
                else:
                    progress.setText("GitHub connected. Choose the separate source install to receive main updates.")
                    git_install()  # This asks for explicit approval before cloning.
                return
            if kind == "key":
                fingerprint = result["fingerprint"]
                answer = QMessageBox.question(
                    page, "Trust GitHub Release Signing Key",
                    "Trust this public signing key for FUTURE Apollo code updates?\n"
                    "Check the fingerprint against a separate trusted source before accepting.\n\n"
                    "SHA-256: " + fingerprint,
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                try:
                    if answer == QMessageBox.StandardButton.Yes:
                        pretty(self.service.import_trusted_key(result["key_path"]))
                        progress.setText("Public signing key installed for future signed updates.")
                    else:
                        progress.setText("Signing key not trusted. No change made.")
                finally:
                    Path(result["key_path"]).unlink(missing_ok=True)
                refresh()
                return
            if not result.get("ok"):
                progress.setText(result.get("error") or result.get("reason") or "No update available.")
                return
            # A successful check with available=False is not an installable update.
            # Never install a stale staged package after Apollo says it is current.
            if kind in {"stage", "combined"} and not result.get("stage_dir"):
                progress.setText(result.get("reason") or "No newer signed update available.")
                return
            if kind == "check":
                progress.setText("New release available." if result.get("available")
                                 else "Apollo is up to date for the chosen channel.")
                return
            if kind == "stage":
                progress.setText("Signed update downloaded and verified. Ready to install.")
                return
            if kind == "combined":
                progress.setText("Release verified. Handing off to the external updater...")
                launch_installer()

        def failed(kind, message):
            set_busy(False)
            progress_bar.setVisible(False)
            progress.setText(f"{kind} failed: {message}")
            pretty({"ok": False, "error": message})

        signals.finished.connect(finished)
        signals.failed.connect(failed)
        signals.progress.connect(progress.setText)

        def update_download_progress(amount, total):
            if total > 0:
                progress_bar.setRange(0, 100)
                progress_bar.setValue(min(100, int(amount * 100 / total)))
            else:
                progress_bar.setRange(0, 0)

        signals.transferred.connect(update_download_progress)

        # Git mode is for existing source checkouts, not signed distribution packages.
        # Run the trusted local Git client without a shell; never execute remote scripts.
        git_process = QProcess(page)
        git_process.setProcessChannelMode(QProcess.MergedChannels)
        git_state = {"output": "", "pending": "", "changed": False, "mode": "update",
                     "outcome": None, "installed": None, "head": None, "target": None, "phase": 0}

        def git_install():
            if state["busy"]:
                return
            destination = self.base.parent.parent / "Apollo-Git"
            script = self.base / "Setup" / "21_INSTALL_GIT_SOURCE.bat"
            if not script.is_file():
                QMessageBox.warning(
                    page, "Git source installer missing",
                    "This Apollo version does not include the Git source installer: " + str(script)
                )
                return
            if destination.exists():
                QMessageBox.warning(
                    page, "Git source folder already exists",
                    f"{destination} already exists. No files will be overwritten. "
                    "If it is an existing Git checkout, open that installation and use "
                    "Update from Git (main)."
                )
                return
            if QMessageBox.question(
                page, "Install Apollo Git source",
                f"Download the latest Apollo source from the canonical GitHub main branch to:\n"
                f"{destination}\n\n"
                "The current Apollo installation and all its memories, voice profiles, "
                "models and projects will remain untouched. This is NOT a signed release. "
                "The new source will require its own Python requirements installation "
                "before first launch. Continue?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            ) != QMessageBox.Yes:
                return
            set_busy(True)
            reset_git_state("install")
            progress_bar.setRange(0, 0)
            progress_bar.setVisible(True)
            progress.setText("Downloading Apollo Git source beside the current installation...")
            git_process.setWorkingDirectory(str(self.base))
            git_process.setProgram("cmd.exe")
            git_process.setArguments([])
            git_process.setNativeArguments(
                '/d /s /c ""' + str(script) + '" --no-pause"'
            )
            git_process.start()
            if not git_process.waitForStarted(1500):
                set_busy(False)
                progress_bar.hide()
                progress.setText("Could not start Git source installation.")

        def git_phase(step, title):
            # The bar represents completed/active workflow checkpoints, not
            # imaginary transfer bytes. Its value never moves backwards.
            git_state["phase"] = max(git_state["phase"], step)
            progress_bar.setRange(0, 6)
            progress_bar.setValue(git_state["phase"])
            progress_bar.setFormat("Step %v of %m")
            progress.setText(title)

        def reset_git_state(mode):
            git_state.update(output="", pending="", changed=False, mode=mode,
                             outcome=None, installed=None, head=None, target=None, phase=0)

        def git_update(check_remote=False):
            if state["busy"] or (window is not None and getattr(window, "_git_update_running", False)):
                return
            if not is_git_checkout():
                if not check_remote:
                    git_install()
                return
            checkout = self.base.parent if (self.base.parent / ".git").exists() else self.base
            script = self.base / "apollo_git_source_update.py"
            if not script.is_file():
                progress.setText("Git updater unavailable: " + str(script))
                return
            from apollo_update import updater_python
            try:
                python = updater_python(self.base)
            except RuntimeError as exc:
                progress.setText(str(exc))
                return
            if not check_remote:
                from apollo_git_backup import default_backup_parent
                destination = default_backup_parent(checkout)
                if QMessageBox.question(
                    page, "Update and restart Apollo",
                    "Apollo will fetch Git main, create a SHA256-verified private backup OUTSIDE Git at:\n"
                    + str(destination) + "\n\n"
                    "Only two known untracked recovery launchers can be archived. "
                    "No other code or existing private data is overwritten. "
                    "Backups are local and UNENCRYPTED.\n\n"
                    "Close any other Apollo processes. If new code is verified, "
                    "Apollo will close first, then a separate progress window will verify the backup, "
                    "install the update and restart Apollo. Continue?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
                ) != QMessageBox.Yes:
                    return
                # Do not start an update while an active user request is still
                # writing its chat state. The backup independently verifies files.
                workspace = getattr(window, "chat_workspace", None)
                gateway = getattr(window, "pages", {}).get("Gateway") if window is not None else None
                if (workspace is not None and (workspace.busy or workspace.io_busy)) or (
                        gateway is not None and gateway.thread is not None):
                    progress.setText("Finish the current chat or Gateway request before updating.")
                    return
            # Shut down the main application BEFORE snapshotting databases/logs.
            # The detached progress window waits for this exact PID to exit.
            if not check_remote and window is not None:
                from apollo_git_offline_update import schedule_offline_update
                worker = None
                try:
                    set_busy(True)
                    progress.setText("Opening the external updater and closing Apollo safely…")
                    worker = schedule_offline_update(self.base, checkout)
                    if not window.close():
                        worker.terminate()
                        worker.wait(timeout=5)
                        raise RuntimeError("Apollo is still busy. Finish the active operation and retry.")
                except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
                    set_busy(False)
                    progress.setText("Could not begin offline update: " + str(exc))
                    advanced_panel.show()
                return
            set_busy(True)
            state["git_check"] = bool(check_remote)
            if window is not None:
                window._git_update_running = True
            reset_git_state("update")
            restart_btn.hide()
            output.clear()
            progress_bar.show()
            git_phase(1, "Checking Apollo installation…")
            # Use the trusted Python helper directly. This avoids cmd quoting,
            # BAT errorlevel propagation and the hidden 'Press any key' pause.
            git_process.setWorkingDirectory(str(checkout))
            git_process.setProgram(python)
            if os.name == "nt":
                git_process.setNativeArguments("")
            env = QProcessEnvironment.systemEnvironment()
            env.insert("GIT_TERMINAL_PROMPT", "0")
            env.insert("GCM_INTERACTIVE", "Never")
            env.insert("PYTHONUNBUFFERED", "1")
            env.insert("PYTHONIOENCODING", "utf-8:backslashreplace")
            git_process.setProcessEnvironment(env)
            args = ["-u", str(script), "--root", str(checkout), "--repair-recovery", "--no-pause"]
            if check_remote:
                args.append("--check-remote")
            git_process.setArguments(args)
            git_process.start()

        def parse_git_line(line):
            if line.startswith("[HEAD] "):
                git_state["head"] = line.split()[-1]
            elif line.startswith("[TARGET] "):
                git_state["target"] = line.split()[-1]
            elif line.startswith("[UPDATE] Fetching"):
                git_phase(2, "Fetching latest Apollo code from GitHub…")
            elif line.startswith("[BACKUP] Writing"):
                git_phase(3, "Backing up and verifying private files…")
            elif line.startswith("[BACKUP PROGRESS]"):
                progress.setText("Backing up private files… " + line.removeprefix("[BACKUP PROGRESS] "))
            elif line.startswith("[UPDATE] Fast-forwarding"):
                git_phase(4, "Installing Apollo source update…")
            elif line.startswith(("[RESTORE]", "[RESTORE CHECK]")):
                git_phase(5, "Checking and restoring missing private files…")
            elif line.startswith("[INSTALLED HEAD] "):
                git_state["installed"] = line.split()[-1]
            elif line.startswith("[UPDATED]"):
                git_state["changed"] = True
                git_state["outcome"] = "updated"
            elif line.startswith("[AVAILABLE]"):
                git_state["outcome"] = "available"
            elif line.startswith("[UP-TO-DATE]"):
                git_state["outcome"] = "current"
            elif line.startswith(("[STOPPED]", "[ERROR]")):
                progress.setText(line)

        def git_output(final=False):
            chunk = bytes(git_process.readAllStandardOutput()).decode("utf-8", errors="replace")
            git_state["output"] = (git_state["output"] + chunk)[-48000:]
            # A QProcess signal can split an output marker in the middle.
            text = git_state["pending"] + chunk.replace("\r", "\n")
            lines = text.split("\n")
            git_state["pending"] = lines.pop() if not final else ""
            for line in lines:
                if git_state["mode"] == "update":
                    parse_git_line(line)
            output.setPlainText(git_state["output"].replace("\r", "\n"))
            output.moveCursor(QTextCursor.End)

        def restart_apollo():
            if state.get("restarting"):
                return
            state["restarting"] = True
            commit = git_state["installed"]
            if window is None or not commit:
                progress.setText("Update installed. Restart required — close and start Apollo manually.")
                state["restarting"] = False
                return
            from apollo_git_restart import schedule_restart
            worker = None
            try:
                worker = schedule_restart(self.base, commit)
                # Close may be vetoed by an ongoing chat/gateway operation.
                # Never leave a helper waiting to start another instance then.
                if not window.close():
                    worker.terminate()
                    worker.wait(timeout=5)
                    raise RuntimeError("Apollo is still busy. Finish the current operation and select Restart Apollo now.")
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
                state["restarting"] = False
                set_busy(False)
                restart_btn.show()
                progress.setText("Update installed. Restart required: " + str(exc))

        restart_btn.clicked.connect(restart_apollo)

        def request_restart(commit):
            git_state["installed"] = commit
            restart_btn.show()
            if window is None:
                git_phase(6, "Update installed. Restart required — close and start Apollo manually.")
                progress_bar.setFormat("Installed — restart required")
                return
            set_busy(True)
            git_phase(6, "Update complete. Restarting Apollo…")
            progress_bar.setFormat("Restarting Apollo…")
            # Give Qt a paint cycle so the final notice is visible. Approval
            # was already collected before the combined update began.
            QTimer.singleShot(800, restart_apollo)

        def git_finished(exit_code, exit_status):
            git_output(final=True)
            if window is not None:
                window._git_update_running = False
            set_busy(False)
            if exit_code != 0 or exit_status != QProcess.NormalExit:
                progress_bar.setFormat("Stopped — review details")
                details = git_state["output"].splitlines()
                cause = next((line for line in reversed(details) if line.startswith("[ERROR]")),
                             next((line for line in reversed(details) if line.startswith("[STOPPED]")),
                                  "No verified update result. See the log below."))
                progress.setText(f"Git operation stopped (exit {exit_code}). {cause}")
                advanced_panel.show()
                return
            if git_state["mode"] == "install":
                destination = self.base.parent.parent / "Apollo-Git"
                progress_bar.setRange(0, 100)
                progress_bar.setValue(100)
                progress_bar.setFormat("Source downloaded")
                progress.setText("Git source downloaded to " + str(destination) +
                                 ". Install dependencies before starting that copy.")
                advanced_panel.show()
                QMessageBox.information(page, "Git source ready",
                    "The separate Git checkout is ready. Run Setup/01_INSTALL_APOLLO.bat, then Setup/02_START_APOLLO.bat. "
                    "Previous Apollo data was not migrated or modified.")
                return
            outcome = git_state["outcome"]
            if outcome == "available" and state.get("git_check"):
                git_phase(6, "New Apollo code available. Choose Update & restart to install.")
                progress_bar.setFormat("Check complete")
            elif outcome == "current":
                # A previous external update can advance disk HEAD while this
                # Apollo process continues to run old imported code.
                running = getattr(window, "_running_git_commit", None)
                head = git_state["head"]
                if running and head and running != head and not state.get("git_check"):
                    request_restart(head)
                else:
                    git_phase(6, "Apollo is already up to date. No new code installed.")
                    progress_bar.setFormat("Up to date")
            elif (outcome == "updated" and not state.get("git_check")
                  and git_state["installed"] and git_state["installed"] == git_state["target"]
                  and git_state["installed"] != git_state["head"]):
                request_restart(git_state["installed"])
            else:
                progress_bar.setFormat("Unverified result")
                progress.setText("Git exited successfully but no verified update result was reported. "
                                 "No restart was attempted. Review the details.")
                advanced_panel.show()

        def git_error(error):
            if error == QProcess.FailedToStart:
                if window is not None:
                    window._git_update_running = False
                set_busy(False)
                progress_bar.setFormat("Could not start Git updater")
                progress.setText("Git updater could not start: " + git_process.errorString())
                advanced_panel.show()

        def preview_git_backup():
            if state["busy"]:
                return
            if not is_git_checkout():
                QMessageBox.information(page, "Backup preview", "Open a Git source checkout first.")
                return
            from apollo_git_backup import preview_backup
            set_busy(True)
            progress.setText("Scanning private files and recovery blockers (read-only)...")
            def worker():
                try:
                    signals.finished.emit("backup-preview", preview_backup(self.base.parent if (self.base.parent / ".git").exists() else self.base))
                except Exception as exc:
                    signals.failed.emit("backup-preview", f"{type(exc).__name__}: {exc}")
            threading.Thread(target=worker, name="ApolloGitBackupPreview", daemon=True).start()

        def restore_from_private_backup():
            if state["busy"]:
                return
            from apollo_git_backup import default_backup_parent, restore_missing
            folder = QFileDialog.getExistingDirectory(
                page, "Select an Apollo private backup snapshot",
                str(default_backup_parent(self.base.parent if (self.base.parent / ".git").exists() else self.base)))
            if not folder:
                return
            if QMessageBox.question(
                page, "Restore only missing private files",
                "Verify the backup and restore MISSING private files from:\n" +
                folder + "\n\nNo existing files will be overwritten. Approve?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            ) != QMessageBox.Yes:
                return
            set_busy(True)
            progress.setText("Verifying backup and restoring missing private files...")
            def worker():
                try:
                    signals.finished.emit("backup-restore",
                        restore_missing(self.base.parent if (self.base.parent / ".git").exists() else self.base, Path(folder), emit=lambda _: None))
                except Exception as exc:
                    signals.failed.emit("backup-restore", f"{type(exc).__name__}: {exc}")
            threading.Thread(target=worker, name="ApolloGitMissingRestore", daemon=True).start()

        backup_preview_btn.clicked.connect(preview_git_backup)
        restore_missing_btn.clicked.connect(restore_from_private_backup)
        git_process.readyReadStandardOutput.connect(git_output)
        git_process.finished.connect(git_finished)
        git_process.errorOccurred.connect(git_error)
        git_btn.clicked.connect(git_update)

        def do_install():
            confirmation = QMessageBox.question(
                page, "Install signed Apollo update",
                "Install the latest VERIFIED staged release and restart Apollo?\n"
                "The external installer backs up code and rolls back on health-check failure.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if confirmation == QMessageBox.StandardButton.Yes:
                launch_installer()

        def do_combined():
            if is_git_checkout():
                git_update()
                return
            if not self.service.status().get("trusted_key"):
                advanced_panel.setVisible(True)
                advanced_toggle.setText("Advanced options ▾")
                QMessageBox.information(
                    page, "Set up secure updates",
                    "Before the first update, use Advanced options to trust the "
                    "verified Apollo release-signing public key. This is a one-time step."
                )
                return
            confirmation = QMessageBox.question(
                page, "Update Apollo from GitHub",
                "Download and verify a signed Apollo update, then close Apollo, install it and restart?\n"
                "Your voice models and user data will not be replaced.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if confirmation == QMessageBox.StandardButton.Yes:
                run_async("combined")

        def local_trust():
            file, _ = QFileDialog.getOpenFileName(
                page, "Select trusted Apollo signing key", "",
                "PEM public keys (*.pem);;All files (*)"
            )
            if file:
                try:
                    from cryptography.hazmat.primitives.serialization import load_pem_public_key
                    data = Path(file).read_bytes()
                    load_pem_public_key(data)
                    fingerprint = hashlib.sha256(data).hexdigest()
                    if QMessageBox.question(
                        page, "Trust signing key", f"Accept SHA-256 fingerprint?\n{fingerprint}",
                        QMessageBox.Yes | QMessageBox.No,
                        QMessageBox.No
                    ) == QMessageBox.Yes:
                        pretty(self.service.import_trusted_key(file))
                        refresh()
                except Exception as exc:
                    QMessageBox.warning(page, "Signing key", str(exc))

        save_btn.clicked.connect(save)
        check_btn.clicked.connect(lambda: git_update(check_remote=True) if is_git_checkout() else run_async("check"))
        stage_btn.clicked.connect(lambda: run_async("stage"))
        install_btn.clicked.connect(do_install)
        combined_btn.clicked.connect(do_combined)
        token_button.clicked.connect(connect_github_token)
        trust_github_btn.clicked.connect(lambda: run_async("key"))
        trust_local_btn.clicked.connect(local_trust)
        refresh()
        if self.service.settings().get("auto_check"):
            QTimer.singleShot(300, lambda: git_update(check_remote=True) if is_git_checkout() else run_async("check"))
        return page
