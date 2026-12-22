# Apollo desktop quality audit — December 22, 2026

## Scope and result

This candidate extends hybrid cloud pull request #74. Audit the actual repository
source at the PR tip, not historic project notes. The checkout excluded private
runtime storage, voice/audio, user workspace and model folders; no personal
databases were migrated or committed. Historical tracked runtime paths still
need a separate, approved repository privacy remediation.

The initial GitHub workflow failure on Windows was a path comparison between
8.3 and long names referring to the same reference WAV. The test now checks
file identity. No validation was removed from remote XTTS authentication or
fixed reference handling.

## Verified layout improvements

- Real Qt 6.8.3 offscreen shell: twelve core page surfaces, 43 installed
  UI-capable module surfaces and 57 observed core/module tab cases. The test
  opens the shell at 1366×768 and 900×600, and builds module surfaces in the
  compact host. It checks visible button, checkbox and ordinary label layout
  minimums and module construction. It does not simulate every user action.
- Prior to the fix, Settings action buttons could collapse to 3 px height at
  1280×720. Settings, System and other forms now scroll instead of forcing
  compressed widgets. In normal laptop-sized Chat, the composer stays
  visible instead of an unnecessary outer scrollbar.
- Headings use their specified font size, long descriptions wrap, and dense
  button rows use grids. Voice Center tabs independently scroll. A few dense
  modules still use horizontal scrolling at compact widths. No controls are
  deleted to make a screen fit.
- Circuit Lab previously failed because its popout callback was connected
  before it existed; it now opens and its popout uses a screen-bounded viewport.

## Responsiveness and resource use

- Connection checks issue one installed-model listing rather than two sequential
  calls and no longer block Qt. Manual installed-model listing also uses a
  single-flight probe. Stale endpoint results are ignored.
- NVIDIA status/process queries use background read-only probes (no extra
  model tool authorization or logging); System only polls while selected.
- Visibility-bound presentation timers stop when their screens are hidden.
  Actual mission, training, microphone and durable background jobs are not
  silently disabled by display visibility.
- Frequent activity display takes a nonblocking module snapshot; while a tool
  holds the manager lock, microphone capture is paused rather than using an
  unverified live record. No capability authorization is bypassed.
- Rebuilding an unchanged job history/status card is avoided.

## Verification and remaining acceptance gates

Run:

    python apollo_health_check.py --root .
    python -m unittest discover -s tests -p 'test_*.py' -v

The new desktop workflow runs real offscreen Qt on Linux and Windows (125%
scale on the Windows job). The fixture copies only source and starts with
disposable runtime data; model listings are stubbed and external network
connections are refused. Separate server readiness and existing regression
workflows must pass before merging. Several historically stale tests were
updated to match current configurable XTTS, shared personality, installer and
signed/Git updater contracts rather than deleted.

This is not an end-to-end benchmark on the owner's Ryzen 3600 / RTX 3060 or a
real rented GPU. Real microphone, Windows device integration, XTTS model
inference, server deployment and inference throughput remain acceptance tests.
No dependency upgrade or live endpoint change was made just to chase a newer
version. Keep the proven runtime pins until a comparison on the target
hardware demonstrates a gain.
