# Apollo Setup

**Start here:** double-click `01_INSTALL_APOLLO.bat` (creates Apollo's private Python environment and opens the setup wizard). Afterwards use the Apollo Desktop shortcut (no CMD window), or double-click `Apollo.vbs` in the parent folder.

| File | What it does |
|---|---|
| `01_INSTALL_APOLLO.bat` | Install/repair core requirements, then open setup |
| `02_START_APOLLO.bat` | Diagnostic launch (CMD visible) |
| `REPAIR_APOLLO_SHORTCUT.bat` | Replace legacy Desktop shortcuts with the new windowless launch |
| `03_UPDATE_APOLLO.bat` | Guarded Git main fast-forward with mandatory verified external private backup and missing-only restore; `--repair-recovery` also archives two known untracked legacy recovery launchers after approval; `--check` is read-only |
| `21_INSTALL_GIT_SOURCE.bat` | Bootstrap a separate Git-connected Apollo next to an existing ZIP installation; `--check` is read-only |
| `22_SETUP_VOICESTUDIO.bat` | Diagnose previously downloaded VoiceStudio source; `--install --with-prerequisites` asks before installing Bun/uv and a separate backend environment |
| `04_REPAIR_VOICE.bat` | Install/repair optional XTTS Python runtime |
| `05_DIAGNOSE.bat` | Check Ollama, XTTS model files, packages and isolated XTTS imports |
| `06_BACKUP.bat` | Create a local, unencrypted data backup ZIP |
| `07_RESTORE_BACKUP.bat` | Restore a user-selected ZIP after confirmation (close Apollo first) |
| `08_UNINSTALL_REQUIREMENTS.bat` | Remove only Apollo's private Python `.venv` after confirmation |
| `09_START_SAFE_MODE.bat` | Troubleshoot without loading risky modules |
| `09_SETUP_FOUNDRY_SANDBOX.bat` | Build the trusted isolated PySide6 Docker test image (requires running Docker Desktop) |
| `14_INSTALL_DOCKER_DESKTOP.bat` | Optional, explicitly confirmed official Docker Desktop installation using winget; complete WSL 2 / Docker first-run setup manually |
| `15_CHECK_FOUNDRY_PREREQUISITES.bat` | Read-only check for Python, PySide6, Ollama coding model, Docker image, WSL and available Windows disk space |
| `17_CHECK_XTTS_GPU.bat` | Read-only XTTS GPU diagnostic for Apollo's own Python, PyTorch CUDA availability and RTX CUDA execution |
| `18_TEST_APOLLO_UPDATER.bat` | **Read-only installer self-test:** verify main-branch Git preflight and execute disposable offline Git/Ed25519 signed-update/rollback regressions in Apollo's private Python environment |
| `16_INSTALL_FOUNDRY_SCIENCE.bat` | Optional, owner-confirmed SymPy and Matplotlib installation inside Apollo's private virtualenv for trusted local app previews |
| `10_SETUP_WIZARD.bat` | Open the setup wizard directly |
| `12_SETUP_RELEASE_SIGNING.bat` | Generate/reuse a persistent signing identity OFFLINE, display its public fingerprint, and guide first secure release setup (no automatic GitHub secret upload or key trust) |
| `11_FINISH_XTTS_SETUP.bat` | Retry XTTS step 10 configuration without uninstalling/reinstalling packages or downloading the model |

The installer offers user-approved Desktop shortcuts after the private Python dependencies install.

The main launch, installer and repair files remain in `apollo_ui/` as **compatibility entry points**. These Setup scripts are user-friendly front doors, not second conflicting installers. The source directory is derived relative to each script, so Apollo can live on drive F:, C: or another drive.

**Backups:** memory, research, voice profiles and workspace projects; excludes external Ollama/XTTS model weights, update keys, caches and private Python packages. Archives are **not encrypted**. Keep the ZIP confidential and do not sync it to a public repository. Backups may include private medical notes. Test restoring on a spare installation first.

**XTTS:** dependency reinstall can be several GB and may need CUDA and FFmpeg. Existing voice profiles and model weights are not automatically erased. If the clean XTTS installer reached 10/10 and failed saving `settings.json`, use `11_FINISH_XTTS_SETUP.bat` after updating the code. It checks the existing model and writes settings without rerunning heavy dependency installs.

**Raspberry Pi 5:** Use `pi/install_pi.sh` from a Linux terminal instead of Windows .bat files. Its headless service has separate requirements and no Windows GUI.

## Docker and Foundry sandbox installers that disappear on double-click

The Docker Desktop installer (`14_INSTALL_DOCKER_DESKTOP.bat`) and the Foundry sandbox image setup (`09_SETUP_FOUNDRY_SANDBOX.bat`) now display a final result and **wait for a keypress** even when an error occurs. Neither should close immediately on a missing Docker CLI, an unavailable engine or a failed image build.

Run `14_INSTALL_DOCKER_DESKTOP.bat` first if Docker is not installed. It asks before invoking the official `winget install` command. After Docker Desktop is installed, finish first-run setup, start its engine and select Linux containers. Then run `09_SETUP_FOUNDRY_SANDBOX.bat` and approve the initial test-image build. Installing Docker Desktop alone does not build Apollo's test image.

Both batches support a read-only `--check` argument for diagnostics (no install/build/approval prompts), plus `--no-pause` for already-attached terminals. The sandbox check additionally verifies that `apollo-foundry-qt:phase1` is present.

For an error that occurs *before* a window can display, use Command Prompt rather than double-clicking:

```bat
cd /d "F:\Apollo\apollo 1\apollo_ui"
call "Setup\14_INSTALL_DOCKER_DESKTOP.bat"
call "Setup\09_SETUP_FOUNDRY_SANDBOX.bat"
```

Adjust the Apollo location to your installation. Keep the Command Prompt open to read actual Docker and `winget` errors. Local summary logs are written to `%TEMP%\Apollo_Docker_Desktop_Setup.log` and `%TEMP%\Apollo_Foundry_Sandbox_Setup.log`.

If you see **Docker CLI found but engine unavailable**, open Docker Desktop and check the WSL 2/backend status, virtualization and available disk space. If you see **not running Linux containers**, change Docker Desktop's container mode. If `winget` is missing, use Docker's official Windows installer, then run the sandbox image setup separately.

The noninteractive Windows CI smoke tests mock Docker; they **never install Docker or pull/build a live image**. A real installation still requires testing on the owner's PC.

**Updater self-test:** Double-click `18_TEST_APOLLO_UPDATER.bat`. It does **not** pull, install, upgrade models, create external accounts or change live Apollo code. It prints a check result, then runs offline signed-release and disposable Git regression tests using private Python. Failure logs are preserved under `%TEMP%\Apollo_Updater_Self_Test.log`. If source code is dirty or the folder is not a real `main` Git checkout, the preflight correctly reports a warning; locally modified private runtime files do not automatically block code-only updates. Fix checkout issues before attempting a real source update. CI uses `--tests-only` because pull request checkouts intentionally have detached HEAD.


## OpenJarvis integration

Run `19_SETUP_OPENJARVIS.bat` once after updating, then open **Apps → OpenJarvis** and choose **Check readiness**. The framework uses a separate environment on Apollo’s drive and preserves Ollama models, voice and existing settings. Optional `--full` and `--native` setup profiles are documented in `docs/architecture/OPENJARVIS_INTEGRATION.md`.

### Optional Intelligence Gateway

See [FreeLLMAPI setup and diagnostics](../docs/architecture/INTELLIGENCE_GATEWAY.md). No external inference or installation is enabled by default.

### Optional shared open-source capability backends

`20_SETUP_CAPABILITIES.bat` installs selected pinned GitHub sources in separate environments under Apollo's storage. Supply backend names, e.g. `20_SETUP_CAPABILITIES.bat kokoro docling crawl4ai`. Choices: `kokoro`, `faster_whisper`, `docling`, `crawl4ai`, `browser_use`, `graphiti`, `gpt_researcher`, `llama_cpp`. Git and Python 3.12/3.13 are required. The Capability Backends page explains installation state and lets the owner select voice, dictation and page-reader backends. Browser Use requires Docker; llama.cpp requires a C++ toolchain; graph/research need local services/models. See `docs/architecture/OPEN_SOURCE_BACKENDS.md` for setup, licences and validation limits.

## Install Git source without a published release

If Apollo was extracted from a ZIP, use **Install Git source (no release)** in Update Centre or run `21_INSTALL_GIT_SOURCE.bat` from this folder. Git for Windows is required. The script clones the latest main branch into a sibling folder named `Apollo-Git` and refuses to overwrite any existing destination.

Your original installation, memory, voice profiles, XTTS weights and workspaces are not touched or automatically migrated. In the new `Apollo-Git\apollo_ui` folder run `Setup\01_INSTALL_APOLLO.bat` once, then launch with the Apollo Desktop shortcut (or `Apollo.vbs`). Once Apollo is running from this real Git checkout, the Update Centre button becomes **Update from Git (main)** for future fast-forward source updates.

Use explicit Apollo Backup / Restore to move private data after confirming the new installation works. Source checkouts are not signed packages and should only be used for code you deliberately approve. Do not delete the original Apollo until its data is safely restored and verified.

**Update Centre mode:** A real Git checkout uses **Update Apollo (Git main)** and **Check Git main** with the guarded helper. A ZIP install uses **Update Apollo (Signed)** (only after publishing a verified release), or **Install Git source (no release)** for a separate checkout. Never bypass a private-data stop from an incoming runtime-cleanup commit. Complete verified backup and owner-reviewed migration first.

## Connect your GitHub token securely

In **Apps → Apollo Updates → Advanced options**, paste your GitHub personal access token in the **password-masked** field and click **Connect GitHub token securely**. Apollo verifies the token using `https://api.github.com/user`, then passes it over standard input to Git Credential Manager with the **Windows Credential Manager** vault selected. The token is never written to Apollo configuration, printed in updater logs or included in the Git remote URL. The field clears immediately when submitted. Only this owner-operated UI can save a token; chat and Foundry cannot.

**Public GitHub main updates need no token.** If using a token for a private repository, give it the smallest repository contents permissions needed. Use a *new* token if an earlier token was ever shared or stored in public Git history. If Git for Windows/Git Credential Manager is missing, the app refuses token storage and explains the prerequisite. Configure/remove old GitHub credentials through Windows Credential Manager. A token does not make a ZIP install into a Git checkout, publish a signed release, or authorize code to bypass approval/safety gates.

## VoiceStudio one-click setup

Open **Voice Centre → VoiceStudio**, select the downloaded VoiceStudio Git checkout and click **Check prerequisites**. **Install / repair VoiceStudio** asks before using WinGet to add missing Bun/uv and before running VoiceStudio's own locked dependency and Python setup, isolated from Apollo. You can let it start/test the local backend after setup. It does not automatically download source code, models or publish releases. Local logs are kept in `storage/logs/`; the alternative BAT is `22_SETUP_VOICESTUDIO.bat` (read-only by default). Follow `docs/architecture/VOICESTUDIO_INTEGRATION.md` for the full instructions.

## Recover from obsolete updater scripts blocking Git

If Git status shows **only** `apollo_ui/Setup/RUN_APOLLO_UPDATER_RECOVERY.bat` and `apollo_ui/Setup/apollo_git_source_update.py` as extra code files, the new updater can archive those **untracked** files into a verified private backup and proceed after explicit owner approval:

```bat
call "Setup\13_UPDATE_GIT_MAIN.bat" --repair-recovery
```

It will not relocate any other code, overwrite a local database, disable Git's safety checks or change the remote. Backups go into the sibling `Apollo-Private-Backups` folder, and missing-only restore runs after the update. In **Apollo Updates → Advanced options** you can preview the snapshot and manually restore missing files from a previously verified snapshot. Store backups on a trusted local drive because they contain unencrypted personal data and keys. For consistent databases, close Apollo and all workers and run the BAT rather than updating while Apollo is writing.


## Windowless startup and custom sound

The normal Apollo shortcut uses the installation's own `.venv/Scripts/pythonw.exe`
with `launch_apollo.pyw`: no batch or CMD is involved. If you installed an
older Apollo shortcut, run `Setup/REPAIR_APOLLO_SHORTCUT.bat` once, confirm
the replacement, then use the new desktop shortcut. You can also open
`Apollo.vbs` directly. Keep the old batch startup available for diagnostics.

Apollo displays a small theme-aware splash while importing the app and
constructing the workspace, then hands off to the existing core startup
animation (or opens the workspace if the animation is disabled). Startup
failures are recorded in `storage/logs/apollo_launch.log` and shown as a
dialog, with setup available for recovery.

In Settings → Appearance → Startup, use **Import custom WAV…**, or open
the startup sounds folder and place a file named `startup.wav` in:

    apollo_ui/storage/media/startup/startup.wav

This is private local storage, not a tracked Git asset. No upload or reset
of user audio is performed during launch. Use standard mono/stereo 8- or
16-bit PCM WAV, 8–96 kHz, under 32 MB and no more than 60 seconds. A clip of
about 4 seconds works best because playback stops when the 4.4-second
animation finishes or is skipped. The existing sound/mute/reduced-motion
preferences continue to apply. Preview the animation to hear the sound;
**Use original startup sound** removes the imported local copy with
confirmation. Missing or invalid custom WAV files use the original chime.
