//! Where the island sits and when it opens, closes and moves. No system calls, so every
//! gesture can be tested with a made-up cursor.
use std::time::{Duration, Instant};

/// Logical size of the open panel; the window adds `MARGIN` on every side for the shadow.
pub const PANEL: (f64, f64) = (680.0, 196.0);
pub const MARGIN: f64 = 70.0;
/// Distance from the edges of the screen, except where a style touches the one it is attached to.
pub const GAP: f64 = 14.0;
/// The longest pill, in a row and in a column. The same numbers are in app.js.
const LONGEST: (f64, f64) = (680.0, 300.0);
/// Dropped closer than this to an edge, the island attaches to it.
const SNAP: f64 = 90.0;
const DRAG_START: f64 = 6.0;

const PILL_DWELL: Duration = Duration::from_millis(260);
const LEAVE_DELAY: Duration = Duration::from_millis(450);
/// Opened by shortcut and never touched: close by itself.
const UNTOUCHED: Duration = Duration::from_secs(8);

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Edge {
    Top,
    Bottom,
    Left,
    Right,
    Free,
}

impl Edge {
    pub const ALL: [(Edge, &'static str); 5] =
        [(Edge::Top, "top"), (Edge::Bottom, "bottom"), (Edge::Left, "left"), (Edge::Right, "right"), (Edge::Free, "free")];

    pub fn name(self) -> &'static str {
        Self::ALL.iter().find(|e| e.0 == self).unwrap().1
    }
}

#[derive(Clone, Copy, PartialEq, Debug)]
pub struct Rect {
    pub left: f64,
    pub top: f64,
    pub right: f64,
    pub bottom: f64,
}

impl Rect {
    fn around(c: (f64, f64), size: (f64, f64), scale: f64) -> Rect {
        let (w, h) = (size.0 * scale / 2.0, size.1 * scale / 2.0);
        Rect { left: c.0 - w, top: c.1 - h, right: c.0 + w, bottom: c.1 + h }
    }

    fn has(&self, p: (f64, f64)) -> bool {
        p.0 >= self.left && p.0 <= self.right && p.1 >= self.top && p.1 <= self.bottom
    }
}

#[derive(Clone, Copy, PartialEq, Debug)]
pub struct Screen {
    pub area: Rect,
    /// Without the taskbar.
    pub work: Rect,
    /// Screen pixels per pixel of the page: the scale of Windows times `zoom`.
    pub scale: f64,
    pub zoom: f64,
    /// Distance from the edge it is attached to.
    pub gap: f64,
}

impl Screen {
    /// The chosen size, or less where the panel is wider than the screen at the scale of Windows.
    pub fn zoom_to_fit(dpi: f64, work: &Rect, size: f64) -> f64 {
        ((work.right - work.left) / (PANEL.0 + 2.0 * GAP) / dpi).clamp(0.5, size)
    }

    pub fn middle(&self) -> (i32, i32) {
        let a = self.area;
        (((a.left + a.right) / 2.0) as i32, ((a.top + a.bottom) / 2.0) as i32)
    }
}

/// Attached edge plus the panel centre as a fraction of the screen.
#[derive(Clone, Copy, PartialEq, Debug)]
pub struct Place {
    pub edge: Edge,
    pub x: f64,
    pub y: f64,
}

impl Default for Place {
    fn default() -> Self {
        Place { edge: Edge::Top, x: 0.5, y: 0.0 }
    }
}

impl Place {
    /// Decide where a panel centred at `c` ends up when it is let go.
    fn dropped(c: (f64, f64), s: &Screen) -> Place {
        let p = Rect::around(c, PANEL, s.scale);
        let gaps = [
            (p.top - s.work.top, Edge::Top),
            (s.work.bottom - p.bottom, Edge::Bottom),
            (p.left - s.work.left, Edge::Left),
            (s.work.right - p.right, Edge::Right),
        ];
        let near = gaps.into_iter().min_by(|a, b| a.0.total_cmp(&b.0)).unwrap();
        Place {
            edge: if near.0 <= SNAP * s.scale { near.1 } else { Edge::Free },
            x: ((c.0 - s.area.left) / (s.area.right - s.area.left)).clamp(0.0, 1.0),
            y: ((c.1 - s.area.top) / (s.area.bottom - s.area.top)).clamp(0.0, 1.0),
        }
    }

    /// Panel centre in screen pixels; the whole panel always fits on the screen.
    fn center(&self, s: &Screen) -> (f64, f64) {
        let (w, h) = ((PANEL.0 / 2.0 + GAP) * s.scale, (PANEL.1 / 2.0 + GAP) * s.scale);
        let near = (GAP - s.gap) * s.scale;
        let (x0, y0) = (s.work.left + w, s.work.top + h);
        let (x1, y1) = ((s.work.right - w).max(x0), (s.work.bottom - h).max(y0));
        let x = (s.area.left + self.x * (s.area.right - s.area.left)).clamp(x0, x1);
        let y = (s.area.top + self.y * (s.area.bottom - s.area.top)).clamp(y0, y1);
        match self.edge {
            Edge::Top => (x, y0 - near),
            Edge::Bottom => (x, y1 + near),
            Edge::Left => (x0 - near, y),
            Edge::Right => (x1 + near, y),
            Edge::Free => (x, y),
        }
    }

    /// The logos stand in a row, or in a column on the sides.
    pub fn pill(&self, (length, thick): (f64, f64)) -> (f64, f64) {
        match self.edge {
            Edge::Left | Edge::Right => (thick, length.clamp(44.0, LONGEST.1)),
            _ => (length.clamp(44.0, LONGEST.0), thick),
        }
    }

    fn pill_rect(&self, s: &Screen, pill: (f64, f64)) -> Rect {
        let (c, size) = (self.center(s), self.pill(pill));
        let (dx, dy) = ((PANEL.0 - size.0) / 2.0 * s.scale, (PANEL.1 - size.1) / 2.0 * s.scale);
        let c = match self.edge {
            Edge::Top => (c.0, c.1 - dy),
            Edge::Bottom => (c.0, c.1 + dy),
            Edge::Left => (c.0 - dx, c.1),
            Edge::Right => (c.0 + dx, c.1),
            Edge::Free => c,
        };
        Rect::around(c, size, s.scale)
    }

    /// The panel plus the strip between it and its edge.
    fn hover_rect(&self, s: &Screen) -> Rect {
        let mut r = Rect::around(self.center(s), PANEL, s.scale);
        match self.edge {
            Edge::Top => r.top = s.area.top,
            Edge::Bottom => r.bottom = s.area.bottom,
            Edge::Left => r.left = s.area.left,
            Edge::Right => r.right = s.area.right,
            Edge::Free => {}
        }
        r
    }
}

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum View {
    /// While a full-screen window covers its screen, or there is nothing to tell.
    Hidden,
    Pill,
    Open,
}

/// What the outside world looks like at one moment.
#[derive(Clone, Copy)]
pub struct Input {
    pub cursor: (f64, f64),
    /// The screen under the cursor.
    pub here: Screen,
    /// A full-screen window covers the screen of the island.
    pub home_covered: bool,
    /// It should only be there when something is going on, and nothing is.
    pub idle: bool,
    pub button: bool,
    /// The left one, which drags. The right one opens the menu.
    pub left_button: bool,
    /// Its menu is open.
    pub menu: bool,
    /// The topmost window under the cursor is the island.
    pub on_island: bool,
    pub toggled: bool,
}

enum Motion {
    Rest,
    /// Button went down on the panel here; not a drag until the cursor moves.
    Pressed((f64, f64)),
    /// Cursor position relative to the panel centre, in logical pixels.
    Dragging((f64, f64)),
    Settling { from: (f64, f64), since: Instant },
}

pub struct Island {
    pub view: View,
    pub place: Place,
    pub screen: Screen,
    /// Panel centre in screen pixels.
    pub center: (f64, f64),
    /// How long and how thick the pill is, as measured by the page.
    pub pill: (f64, f64),
    motion: Motion,
    dwell: Option<Instant>,
    left: Option<Instant>,
    entered: bool,
    opened: Instant,
    was_down: bool,
}

impl Island {
    pub fn new(place: Place, screen: Screen, now: Instant) -> Island {
        Island {
            view: View::Hidden,
            place,
            screen,
            center: place.center(&screen),
            pill: (120.0, 44.0),
            motion: Motion::Rest,
            dwell: None,
            left: None,
            entered: false,
            opened: now,
            was_down: false,
        }
    }

    pub fn dragging(&self) -> bool {
        matches!(self.motion, Motion::Dragging(_))
    }

    /// Being dragged or gliding to its place.
    pub fn moving(&self) -> bool {
        matches!(self.motion, Motion::Dragging(_) | Motion::Settling { .. })
    }

    /// Whether a click here is meant for the open panel, not for what lies behind its shadow.
    pub fn takes(&self, p: (f64, f64)) -> bool {
        self.view == View::Open
            && (!matches!(self.motion, Motion::Rest) || Rect::around(self.center, PANEL, self.screen.scale).has(p))
    }

    pub fn move_to(&mut self, place: Place, screen: Screen) {
        self.place = place;
        self.screen = screen;
        self.center = place.center(&screen);
        self.motion = Motion::Rest;
    }

    /// Returns true when the island was just dropped at a new place.
    pub fn step(&mut self, now: Instant, i: &Input) -> bool {
        let pressed = i.button && !self.was_down;
        self.was_down = i.button;
        if self.view != View::Open {
            self.step_closed(now, i);
            return false;
        }
        match self.motion {
            Motion::Dragging(grab) => {
                let s = i.here.scale;
                self.screen = i.here;
                self.center = (i.cursor.0 - grab.0 * s, i.cursor.1 - grab.1 * s);
                if i.button {
                    return false;
                }
                self.place = Place::dropped(self.center, &i.here);
                self.motion = Motion::Settling { from: self.center, since: now };
                (self.left, self.entered) = (None, true);
                return true;
            }
            Motion::Settling { from, since } => {
                let to = self.place.center(&self.screen);
                let t = (now - since).as_secs_f64() * 20.0;
                let k = (1.0 + t) * (-t).exp();
                self.center = (to.0 + (from.0 - to.0) * k, to.1 + (from.1 - to.1) * k);
                if (from.0 - to.0).hypot(from.1 - to.1) * k < 0.5 {
                    self.center = to;
                    self.motion = Motion::Rest;
                }
                return false;
            }
            Motion::Pressed(at) => {
                if !i.button {
                    self.motion = Motion::Rest;
                } else if (i.cursor.0 - at.0).hypot(i.cursor.1 - at.1) >= DRAG_START * self.screen.scale {
                    let s = self.screen.scale;
                    self.motion = Motion::Dragging(((at.0 - self.center.0) / s, (at.1 - self.center.1) / s));
                }
                return false;
            }
            Motion::Rest => {}
        }

        if pressed && i.left_button && i.on_island && Rect::around(self.center, PANEL, self.screen.scale).has(i.cursor) {
            self.motion = Motion::Pressed(i.cursor);
            return false;
        }
        let mut close = i.toggled;
        if i.menu || self.place.hover_rect(&self.screen).has(i.cursor) {
            self.entered = true;
            self.left = None;
        } else if self.entered {
            close |= now - *self.left.get_or_insert(now) >= LEAVE_DELAY && !i.button;
        } else {
            close |= now - self.opened >= UNTOUCHED;
        }
        if close {
            self.dwell = None;
            self.view = self.resting(i);
        }
        false
    }

    fn resting(&self, i: &Input) -> View {
        if i.home_covered || i.idle { View::Hidden } else { View::Pill }
    }

    fn step_closed(&mut self, now: Instant, i: &Input) {
        // Only the pill itself opens it. The edge of a screen does not: the cursor goes there for close buttons and tabs.
        let on_pill = self.view == View::Pill && self.place.pill_rect(&self.screen, self.pill).has(i.cursor);
        let mut open = i.toggled;
        // Dragging something else over the pill must not open the island.
        if on_pill && !i.button {
            open |= now - *self.dwell.get_or_insert(now) >= PILL_DWELL;
        } else {
            self.dwell = None;
        }
        if open {
            // The shortcut brings an attached island to the screen in use.
            if self.place.edge != Edge::Free {
                self.screen = i.here;
            }
            self.center = self.place.center(&self.screen);
            self.motion = Motion::Rest;
            self.view = View::Open;
            (self.dwell, self.left, self.entered, self.opened) = (None, None, false, now);
        } else {
            self.view = self.resting(i);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn screen(left: f64, w: f64, h: f64, scale: f64) -> Screen {
        let area = Rect { left, top: 0.0, right: left + w, bottom: h };
        Screen { area, work: Rect { bottom: h - 48.0 * scale, ..area }, scale, zoom: 1.0, gap: GAP }
    }

    /// Two screens side by side, like a desk with a wide main screen on the left.
    struct Desk {
        isl: Island,
        now: Instant,
        input: Input,
        screens: [Screen; 2],
        dropped: usize,
    }

    impl Desk {
        fn new() -> Desk {
            let a = screen(0.0, 5120.0, 1440.0, 1.0);
            let b = screen(5120.0, 2560.0, 1440.0, 1.5);
            let now = Instant::now();
            let input = Input {
                cursor: (900.0, 700.0), here: a, home_covered: false, idle: false, button: false,
                left_button: true, menu: false, on_island: false, toggled: false,
            };
            let mut d = Desk { isl: Island::new(Place::default(), a, now), now, input, screens: [a, b], dropped: 0 };
            d.wait(50);
            d
        }

        fn wait(&mut self, ms: u64) {
            for _ in 0..ms.div_ceil(10) {
                self.now += Duration::from_millis(10);
                let i = &mut self.input;
                i.here = self.screens[(i.cursor.0 >= 5120.0) as usize];
                i.on_island = self.isl.view == View::Open
                    && Rect::around(self.isl.center, PANEL, self.isl.screen.scale).has(i.cursor);
                self.dropped += self.isl.step(self.now, i) as usize;
                self.input.toggled = false;
            }
        }

        fn at(&mut self, x: f64, y: f64, ms: u64) -> View {
            self.input.cursor = (x, y);
            self.wait(ms);
            self.isl.view
        }

        fn toggle(&mut self) {
            self.input.toggled = true;
            self.wait(10);
        }

        /// Open, grab the middle of the panel and let go with its centre at (x, y).
        fn drag(&mut self, x: f64, y: f64) {
            if self.isl.view != View::Open {
                self.toggle();
            }
            let c = self.isl.center;
            self.at(c.0, c.1, 30);
            self.input.button = true;
            self.wait(20);
            self.at((c.0 + x) / 2.0, (c.1 + y) / 2.0, 30);
            self.at(x, y, 30);
            assert!(self.isl.dragging());
            self.input.button = false;
            self.wait(600);
            assert!(!self.isl.moving());
        }
    }

    #[test]
    fn leaving_closes_after_a_moment() {
        let mut d = Desk::new();
        assert_eq!(d.at(2560.0, 36.0, 400), View::Open);
        // Up to the edge of the screen it still counts as on the panel.
        assert_eq!(d.at(2300.0, 0.0, 2000), View::Open);
        assert_eq!(d.at(2560.0, 600.0, 300), View::Open);
        assert_eq!(d.at(2560.0, 600.0, 300), View::Pill);
    }

    #[test]
    fn the_edge_of_a_screen_does_not_open_it() {
        let mut d = Desk::new();
        d.drag(3966.0, 106.0);
        let home = (d.isl.screen, d.isl.center);
        d.at(2600.0, 600.0, 600);
        // Above the pill, beside it, and the same spot on the other screen on the way to a close button.
        for (x, y) in [(7600.0, 0.0), (7103.0, 0.0), (3966.0, 0.0), (4200.0, 0.0)] {
            assert_eq!(d.at(x, y, 1000), View::Pill, "{x}");
            assert_eq!((d.isl.screen, d.isl.center), home);
        }
    }

    #[test]
    fn resting_on_the_pill_opens_it() {
        for (x, y, on, beside) in [
            (1500.0, 130.0, (1500.0, 36.0), (1600.0, 36.0)),
            (4800.0, 700.0, (5084.0, 750.0), (5000.0, 700.0)),
        ] {
            let mut d = Desk::new();
            d.drag(x, y);
            assert_eq!(d.at(2600.0, 600.0, 600), View::Pill);
            assert_eq!(d.at(beside.0, beside.1, 600), View::Pill);
            assert_eq!(d.at(on.0, on.1, 150), View::Pill);
            assert_eq!(d.at(on.0, on.1, 200), View::Open);
        }
    }

    #[test]
    fn other_drags_and_full_screen_do_not_open_it() {
        let mut d = Desk::new();
        d.input.button = true;
        assert_eq!(d.at(2560.0, 36.0, 500), View::Pill);
        d.input.button = false;
        d.input.home_covered = true;
        assert_eq!(d.at(2560.0, 36.0, 500), View::Hidden);
    }

    #[test]
    fn it_can_stay_away_while_nothing_is_going_on() {
        let mut d = Desk::new();
        d.input.idle = true;
        assert_eq!(d.at(2560.0, 36.0, 500), View::Hidden);
        d.toggle();
        assert_eq!(d.at(2560.0, 36.0, 500), View::Open);
        assert_eq!(d.at(2560.0, 700.0, 500), View::Hidden);
        d.input.idle = false;
        d.wait(10);
        assert_eq!(d.isl.view, View::Pill);
    }

    #[test]
    fn the_right_button_opens_the_menu_and_does_not_drag() {
        let mut d = Desk::new();
        d.toggle();
        let c = d.isl.center;
        d.at(c.0, c.1, 30);
        (d.input.button, d.input.left_button) = (true, false);
        d.at(c.0 + 100.0, c.1, 50);
        d.input.button = false;
        assert!(!d.isl.moving());
        // It waits for the menu, wherever the cursor goes.
        d.input.menu = true;
        assert_eq!(d.at(c.0, 900.0, 9000), View::Open);
        d.input.menu = false;
        assert_eq!(d.at(c.0, 900.0, 300), View::Open);
        assert_eq!(d.at(c.0, 900.0, 300), View::Pill);
        assert_eq!((d.isl.center, d.dropped), (c, 0));
    }

    #[test]
    fn shortcut_toggles_and_an_ignored_panel_closes() {
        let mut d = Desk::new();
        assert_eq!(d.isl.view, View::Pill);
        d.toggle();
        assert_eq!(d.isl.view, View::Open);
        d.toggle();
        assert_eq!(d.isl.view, View::Pill);
        d.toggle();
        d.wait(8100);
        assert_eq!(d.isl.view, View::Pill);
    }

    #[test]
    fn clicks_beside_the_panel_are_not_for_it() {
        let mut d = Desk::new();
        assert!(!d.isl.takes(d.isl.center));
        d.toggle();
        let (x, y) = d.isl.center;
        assert!(d.isl.takes((x + 339.0, y)) && !d.isl.takes((x + 345.0, y)) && !d.isl.takes((x, y + 100.0)));
        // Except while it is dragged: the cursor may get ahead of it.
        d.at(x, y, 30);
        d.input.button = true;
        d.wait(20);
        d.at(x + 50.0, y, 10);
        assert!(d.isl.takes((x + 900.0, y)));
    }

    #[test]
    fn it_keeps_clear_of_a_taskbar_on_any_side() {
        let mut s = screen(0.0, 2000.0, 1000.0, 1.0);
        s.work = Rect { left: 60.0, top: 50.0, right: 1930.0, bottom: 920.0 };
        for (edge, center) in [(Edge::Top, (1000.0, 162.0)), (Edge::Bottom, (1000.0, 808.0)),
                               (Edge::Left, (414.0, 500.0)), (Edge::Right, (1576.0, 500.0))] {
            let place = Place { edge, x: 0.5, y: 0.5 };
            assert_eq!(place.center(&s), center);
            assert_eq!(Place::dropped(center, &s).edge, edge);
        }
    }

    #[test]
    fn it_shrinks_only_where_it_would_not_fit() {
        let work = |right| Rect { left: 0.0, top: 0.0, right, bottom: 1000.0 };
        for size in [0.85, 1.0, 1.2] {
            assert_eq!(Screen::zoom_to_fit(1.5, &work(2560.0), size), size);
            assert_eq!(Screen::zoom_to_fit(2.0, &work(1062.0), size), 0.75);
            // A screen that is not there yet.
            assert_eq!(Screen::zoom_to_fit(1.0, &work(0.0), size), 0.5);
        }
    }

    #[test]
    fn a_long_pill_keeps_to_its_window() {
        let place = |edge| Place { edge, x: 0.5, y: 0.5 };
        assert_eq!(place(Edge::Top).pill((900.0, 36.0)), (680.0, 36.0));
        assert_eq!(place(Edge::Left).pill((900.0, 40.0)), (40.0, 300.0));
        assert_eq!(place(Edge::Left).pill((10.0, 44.0)), (44.0, 44.0));
    }

    #[test]
    fn a_style_can_touch_the_edge_it_is_attached_to() {
        let s = Screen { gap: 0.0, ..screen(0.0, 2000.0, 1000.0, 1.0) };
        for (edge, center) in [(Edge::Top, (1000.0, 98.0)), (Edge::Bottom, (1000.0, 854.0)),
                               (Edge::Left, (340.0, 500.0)), (Edge::Right, (1660.0, 500.0)), (Edge::Free, (1000.0, 500.0))] {
            let place = Place { edge, x: 0.5, y: 0.5 };
            assert_eq!(place.center(&s), center);
        }
        // Along the edge it still keeps clear of the corners.
        assert_eq!(Place { edge: Edge::Top, x: 0.0, y: 0.0 }.center(&s), (354.0, 98.0));
        assert_eq!(Place::default().pill_rect(&s, (120.0, 36.0)), Rect { left: 940.0, top: 0.0, right: 1060.0, bottom: 36.0 });
    }

    #[test]
    fn a_click_does_not_move_it() {
        let mut d = Desk::new();
        d.toggle();
        let c = d.isl.center;
        d.at(c.0, c.1, 30);
        d.input.button = true;
        d.at(c.0 + 3.0, c.1, 200);
        d.input.button = false;
        d.wait(50);
        assert_eq!((d.isl.center, d.dropped, d.isl.view), (c, 0, View::Open));
    }

    #[test]
    fn dropped_near_each_edge_it_attaches_there() {
        // Drop point, edge, resting centre, then where the pill is.
        for (x, y, edge, center, pill) in [
            (330.0, 700.0, Edge::Left, (354.0, 700.0), (36.0, 720.0)),
            (4800.0, 700.0, Edge::Right, (4766.0, 700.0), (5084.0, 720.0)),
            (1500.0, 1250.0, Edge::Bottom, (1500.0, 1280.0), (1500.0, 1356.0)),
            (1500.0, 130.0, Edge::Top, (1500.0, 112.0), (1500.0, 36.0)),
        ] {
            let mut d = Desk::new();
            d.drag(x, y);
            assert_eq!((d.isl.place.edge, d.isl.center, d.dropped), (edge, center, 1));
            assert_eq!(d.at(2600.0, 600.0, 600), View::Pill, "{edge:?}");
            assert_eq!(d.at(pill.0, pill.1, 500), View::Open, "{edge:?}");
            assert_eq!(d.isl.center, center);
        }
    }

    #[test]
    fn dropped_in_the_middle_it_floats_as_a_pill() {
        let mut d = Desk::new();
        d.drag(2000.0, 700.0);
        assert_eq!((d.isl.place.edge, d.isl.center), (Edge::Free, (2000.0, 700.0)));
        assert_eq!(d.at(900.0, 100.0, 600), View::Pill);
        assert_eq!(d.at(2560.0, 0.0, 600), View::Pill);
        assert_eq!(d.at(2000.0, 700.0, 400), View::Open);
    }

    #[test]
    fn it_can_move_to_a_screen_with_another_scale() {
        let mut d = Desk::new();
        d.drag(7200.0, 700.0);
        assert_eq!(d.isl.place.edge, Edge::Right);
        assert_eq!(d.isl.screen, d.screens[1]);
        assert_eq!(d.isl.center.0, 7680.0 - (340.0 + 14.0) * 1.5);
        assert_eq!(d.at(900.0, 700.0, 600), View::Pill);
    }

    #[test]
    fn the_panel_stays_on_the_screen_in_a_corner() {
        let mut d = Desk::new();
        d.drag(100.0, 1400.0);
        let r = Rect::around(d.isl.center, PANEL, 1.0);
        assert!(r.left >= 0.0 && r.bottom <= d.screens[0].work.bottom, "{r:?}");
    }
}
