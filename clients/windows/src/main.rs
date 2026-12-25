fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    // Local diagnostics: they print to this terminal only and send nothing.
    match args.first().map(String::as_str) {
        Some("windows") => std::process::exit(freefall_windows::diag::windows()),
        Some("elements") => std::process::exit(freefall_windows::diag::elements(&args[1..])),
        Some("capture-smoke") => std::process::exit(freefall_windows::diag::capture_smoke()),
        Some("mic") => {
            let seconds = args.get(1).and_then(|v| v.parse::<u32>().ok()).unwrap_or(2);
            std::process::exit(freefall_windows::diag::mic(seconds));
        }
        Some("record") => {
            std::process::exit(freefall_windows::diag::record(&args[1..]));
        }
        Some("confirm-demo") => {
            let seconds = args.get(1).and_then(|v| v.parse::<u32>().ok()).unwrap_or(20);
            std::process::exit(freefall_windows::diag::confirm_demo(seconds));
        }
        Some("overlay-demo") => {
            let seconds = args.get(1).and_then(|v| v.parse::<u32>().ok()).unwrap_or(4);
            let preview = args.get(2).map(String::as_str);
            std::process::exit(freefall_windows::diag::overlay_demo(seconds, preview));
        }
        Some("cursor-demo") => {
            let seconds = args.get(1).and_then(|v| v.parse::<u32>().ok()).unwrap_or(4);
            let preview = args.get(2).map(String::as_str);
            std::process::exit(freefall_windows::diag::cursor_demo(seconds, preview));
        }
        _ => {}
    }
    std::process::exit(run(args));
}

fn run(args: Vec<String>) -> i32 {
    use freefall_client_core::{fakes, runner};
    use freefall_windows::{proc, wnd};

    let parsed = match runner::parse_args(&args) {
        Ok(args) => args,
        Err(error) => {
            eprintln!("{error}");
            return 2;
        }
    };
    let (backends, target) = if parsed.fake {
        (
            fakes::backends(parsed.private.as_ref().map(|_| runner::FAKE_TARGET)).0,
            parsed.private.as_ref().map(|_| runner::FAKE_TARGET),
        )
    } else {
        let backends = match freefall_windows::real_backends() {
            Ok(backends) => backends,
            Err(error) => {
                eprintln!("{error}");
                return 2;
            }
        };
        let target = match parsed.private.as_deref() {
            Some(query) => {
                wnd::resolve(&wnd::list(), query, &proc::image_path).map(|(binding, _)| binding)
            }
            None => None,
        };
        if parsed.private.is_some() && target.is_none() {
            eprintln!(
                "error: no on-screen window for private target {:?}",
                parsed.private.as_deref().unwrap_or_default()
            );
            return 1;
        }
        (backends, target)
    };
    // The interactive confirmation flow is the platform half of
    // `--confirm interactive`: a human sees every risky command before the
    // client answers. Without it, drive mode stays refused in `parse_args`.
    let confirmer: Option<Box<dyn freefall_client_core::safety::Confirmer>> = match parsed.confirm {
        runner::ConfirmMode::Interactive => Some(Box::new(
            freefall_windows::confirm::WinConfirmer::new(),
        )),
        runner::ConfirmMode::Deny | runner::ConfirmMode::Approve => None,
    };
    match runner::run_with_policy(
        freefall_windows::CLIENT_NAME,
        &parsed,
        backends,
        target,
        confirmer,
    ) {
        Ok(lines) => {
            for line in lines {
                println!("{line}");
            }
            0
        }
        Err(error) => {
            eprintln!("error: {error}");
            1
        }
    }
}
