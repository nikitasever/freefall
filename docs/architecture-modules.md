# Freefall Module & UI Architecture Map

This document records the clean modularization completed in the single-monitor architecture pass.

## 1. Windows Launcher (`scripts/freefall-windows.ps1`)

The monolithic 3,650-line launcher was split into a **2,314-line** coordinator plus four dot-sourced UTF-8 BOM submodules under `scripts/ui/`:

| File | Lines | Responsibility |
|---|---:|---|
| [freefall-windows.ps1](../scripts/freefall-windows.ps1) | 2,314 | Process lifecycle, pipes, background/isolated workers, dispatcher timer, AST-tested core functions (`Submit-Task`, `Send-ClientCommand`, `Start-LiveSession`, `Send-Isolated`, `Silence-AutoVoice`, `Speak-AutoStatus`, `Add-BoundedLine`, `*52`, `*65`). |
| [ui/ui-settings.ps1](../scripts/ui/ui-settings.ps1) | 113 | Provider/decider/STT/TTS defaults, `Has-GeminiKey`, `Test-CloudTtsReady`, `Initialize-LocalModelScan`, `Poll-Models35`, `Update-ApiKeyBadges`, `Get-SelectedMode`. |
| [ui/ui-xaml.ps1](../scripts/ui/ui-xaml.ps1) | 674 | Full WPF XAML definition (`$xaml`). |
| [ui/ui-i18n.ps1](../scripts/ui/ui-i18n.ps1) | 239 | RU/EN resource table (`$script:words`), `Ui`, and `Set-PanelLanguage`. |
| [ui/ui-events.ps1](../scripts/ui/ui-events.ps1) | 333 | Button/toggle/keyboard/tray/window lifecycle handlers, `Set-TrayLanguage`, `Invoke-OnboardingWizard`. |

All files are syntax-checked on every run of [check-windows-powershell.ps1](../scripts/check-windows-powershell.ps1).

## 2. Versioned Python Modules (`src/freefall/`)

An import-graph audit found **92** milestone-numbered modules (`fooNN.py`) and **0 unreferenced** modules. Rather than breaking imports with a mass rename, every module is indexed and drift-tested in [domains.py](../src/freefall/domains.py) (verified by [test_domains.py](../tests/test_domains.py)).

### Multi-Version Stems (Why All 6 Still Exist)

| Stem | Files | Distinction |
|---|---|---|
| `art` | `art48.py`, `art62.py` | Editorial artwork palettes (`48`) vs layered RGB Paint projection (`62`). |
| `office` | `office44.py`, `office66.py` | Isolated recoverable Office edits (`44`) vs screen-space Office ranges & DPAPI checkpoints (`66`). |
| `parallel` | `parallel23.py`, `parallel59.py` | Explicit HWND-bound worker groups (`23`) vs bound Word/YouTube jobs for Unified (`59`). |
| `studio` | `studio19.py`, `studio45.py`, `studio55.py`, `studio62.py` | Photo/browser jobs (`19`), resumable exports (`45`), model-free UIA lessons (`55`), supervised Studio processes (`62`). |
| `visual` | `visual16.py`, `visual56.py` | Per-window UIA visual navigation (`16`) vs window-scoped UIA goal execution (`56`). |
| `workspace` | `workspace27.py`, `workspace59.py` | Reversible tiling & notes (`27`) vs confirmed three-window Unified workspace (`59`). |

### Rule Going Forward

Extend the canonical module in `freefall.domains.DOMAINS` instead of adding new `foo67.py` files. Any new versioned module fails `tests/test_domains.py` until explicitly registered.
