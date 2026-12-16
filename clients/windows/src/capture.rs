//! Pixel composition shared by the Windows capture backend and its tests.

use freefall_client_core::privacy::{self, TargetBinding};

pub(crate) fn kept_window(
    owner: TargetBinding,
    rect: [f64; 4],
    target: TargetBinding,
    display: [f64; 4],
    keep: &[[f64; 4]],
) -> bool {
    owner == target
        && privacy::intersect(rect, display).is_some_and(|clipped| keep.contains(&clipped))
}

pub(crate) fn composite(
    canvas: &mut [u8],
    canvas_size: [u32; 2],
    region: [f64; 4],
    source: &[u8],
    source_size: [u32; 2],
    rect: [f64; 4],
) -> Result<(), String> {
    let [canvas_width, canvas_height] = canvas_size;
    let [source_width, source_height] = source_size;
    let expected = (source_width as usize)
        .checked_mul(source_height as usize)
        .and_then(|n| n.checked_mul(4))
        .ok_or("capture: source frame size overflow")?;
    let canvas_size = (canvas_width as usize)
        .checked_mul(canvas_height as usize)
        .and_then(|n| n.checked_mul(4))
        .ok_or("capture: canvas size overflow")?;
    if source_width == 0
        || source_height == 0
        || source.len() != expected
        || canvas.len() != canvas_size
        || !rect.iter().all(|n| n.is_finite())
        || !region.iter().all(|n| n.is_finite())
        || rect[2] <= 0.0
        || rect[3] <= 0.0
        || region[2] <= 0.0
        || region[3] <= 0.0
    {
        return Err("capture: invalid composition geometry or pixel buffer".into());
    }
    let left = rect[0].max(region[0]);
    let top = rect[1].max(region[1]);
    let right = (rect[0] + rect[2]).min(region[0] + region[2]);
    let bottom = (rect[1] + rect[3]).min(region[1] + region[3]);
    if right <= left || bottom <= top {
        return Ok(());
    }
    let x0 = (left - region[0]).floor().max(0.0) as u32;
    let y0 = (top - region[1]).floor().max(0.0) as u32;
    let x1 = ((right - region[0]).ceil() as u32).min(canvas_width);
    let y1 = ((bottom - region[1]).ceil() as u32).min(canvas_height);
    let canvas_stride = canvas_width as usize * 4;
    let source_stride = source_width as usize * 4;
    for y in y0..y1 {
        let global_y = region[1] + f64::from(y) + 0.5;
        let source_y = (((global_y - rect[1]) / rect[3]) * f64::from(source_height))
            .floor()
            .clamp(0.0, f64::from(source_height - 1)) as usize;
        for x in x0..x1 {
            let global_x = region[0] + f64::from(x) + 0.5;
            let source_x = (((global_x - rect[0]) / rect[2]) * f64::from(source_width))
                .floor()
                .clamp(0.0, f64::from(source_width - 1)) as usize;
            let from = source_y * source_stride + source_x * 4;
            let to = y as usize * canvas_stride + x as usize * 4;
            canvas[to..to + 4].copy_from_slice(&source[from..from + 4]);
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn composites_only_the_window_rectangle_and_leaves_the_rest_black() {
        let mut canvas = vec![0; 4 * 4 * 4];
        let source = [
            1, 0, 0, 255, 2, 0, 0, 255, //
            3, 0, 0, 255, 4, 0, 0, 255,
        ];
        composite(
            &mut canvas,
            [4, 4],
            [10.0, 20.0, 4.0, 4.0],
            &source,
            [2, 2],
            [11.0, 21.0, 2.0, 2.0],
        )
        .unwrap();
        let value = |x: usize, y: usize| canvas[(y * 4 + x) * 4];
        assert_eq!(
            (value(1, 1), value(2, 1), value(1, 2), value(2, 2)),
            (1, 2, 3, 4)
        );
        assert_eq!(value(0, 0), 0);
        assert_eq!(value(3, 3), 0);
    }

    #[test]
    fn rejects_invalid_buffers_instead_of_indexing_them() {
        let mut canvas = vec![0; 4];
        assert!(
            composite(
                &mut canvas,
                [2, 2],
                [0.0, 0.0, 2.0, 2.0],
                &[],
                [1, 1],
                [0.0, 0.0, 1.0, 1.0]
            )
            .is_err()
        );
    }

    #[test]
    fn selects_clipped_private_windows_by_process_instance_and_rect() {
        let target = TargetBinding {
            pid: 7,
            start_time: 10,
        };
        let other = TargetBinding {
            pid: 8,
            start_time: 10,
        };
        let display = [0.0, 0.0, 500.0, 500.0];
        let keep = [[0.0, 20.0, 50.0, 100.0]];
        let crossing = [-50.0, 20.0, 100.0, 100.0];

        assert!(kept_window(target, crossing, target, display, &keep));
        assert!(!kept_window(other, crossing, target, display, &keep));
        assert!(!kept_window(
            target,
            [100.0, 100.0, 10.0, 10.0],
            target,
            display,
            &keep
        ));
    }
}
