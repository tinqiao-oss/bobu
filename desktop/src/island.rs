//! Where the island sits and when it opens, closes and moves. No system calls, so every
//! gesture can be tested with a made-up cursor.
use std::time::{Duration, Instant};

/// Logical size of the open panel.
pub const PANEL: (f64, f64) = (680.0, 196.0);
/// For the shadow.
const MARGIN: f64 = 70.0;
/// Logical size of the window. The pill is always in its middle and the panel opens to any side of it,
/// so that neither has to move inside the window while the window itself moves.
pub const WINDOW: (f64, f64) = (2.0 * (PANEL.0 + MARGIN), 2.0 * (PANEL.1 + MARGIN));
/// Distance from the edges of the screen, except where a style touches the one it is attached to.
pub const GAP: f64 = 14.0;
/// The longest pill, in a row and in a column. The same numbers are in app.js.
const LONGEST: (f64, f64) = (680.0, 300.0);
/// Dropped closer than this to an edge, the pill attaches to it.
const SNAP: f64 = 48.0;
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
    /// Screen pixels per pixel of the page: the scale of Windows times the chosen size.
    pub scale: f64,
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

/// Attached edge plus the centre of the pill as a fraction of the screen, where 0 and 1 are its corners.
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
    /// Decide where the pill ends up when it is let go with its centre at `c`.
    fn dropped(&self, c: (f64, f64), pill: (f64, f64), s: &Screen) -> Place {
        let (a, w) = (s.area, s.work);
        // Which edges it is close to.
        let near = |place: &Place| {
            let p = Rect::around(c, place.pill(pill), s.scale);
            [p.top - w.top, w.bottom - p.bottom, p.left - w.left, w.right - p.right].map(|gap| gap <= SNAP * s.scale)
        };
        // In a corner there are two. The one closer to its middle counts.
        let edges = [(c.1 - w.top, Edge::Top), (w.bottom - c.1, Edge::Bottom), (c.0 - w.left, Edge::Left), (w.right - c.0, Edge::Right)];
        let edge = near(self).into_iter().zip(edges).filter(|(near, _)| *near).map(|(_, e)| e).min_by(|a, b| a.0.total_cmp(&b.0));
        let place = Place {
            edge: edge.map_or(Edge::Free, |e| e.1),
            x: ((c.0 - a.left) / (a.right - a.left)).clamp(0.0, 1.0),
            y: ((c.1 - a.top) / (a.bottom - a.top)).clamp(0.0, 1.0),
        };
        // It goes all the way into a corner and stays there when it gets longer or shorter.
        let [top, bottom, left, right] = near(&place);
        let corner = |start: bool, end: bool, at: f64| if start { 0.0 } else if end { 1.0 } else { at };
        Place { x: corner(left, right, place.x), y: corner(top, bottom, place.y), ..place }
    }

    /// The point closest to `c` where the whole of something this big fits on the screen, at the attached edge.
    fn fit(&self, c: (f64, f64), size: (f64, f64), s: &Screen) -> (f64, f64) {
        let (w, h) = ((size.0 / 2.0 + GAP) * s.scale, (size.1 / 2.0 + GAP) * s.scale);
        let near = (GAP - s.gap) * s.scale;
        let (x0, y0) = (s.work.left + w, s.work.top + h);
        let (x1, y1) = ((s.work.right - w).max(x0), (s.work.bottom - h).max(y0));
        let (x, y) = (c.0.clamp(x0, x1), c.1.clamp(y0, y1));
        match self.edge {
            Edge::Top => (x, y0 - near),
            Edge::Bottom => (x, y1 + near),
            Edge::Left => (x0 - near, y),
            Edge::Right => (x1 + near, y),
            Edge::Free => (x, y),
        }
    }

    /// Centre of the pill in screen pixels.
    fn center(&self, pill: (f64, f64), s: &Screen) -> (f64, f64) {
        let a = s.area;
        let c = (a.left + self.x * (a.right - a.left), a.top + self.y * (a.bottom - a.top));
        self.fit(c, self.pill(pill), s)
    }

    /// The logos stand in a row, or in a column on the sides.
    pub fn pill(&self, (length, thick): (f64, f64)) -> (f64, f64) {
        match self.edge {
            Edge::Left | Edge::Right => (thick, length.clamp(44.0, LONGEST.1)),
            _ => (length.clamp(44.0, LONGEST.0), thick),
        }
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
    /// Button went down on the island here; not a drag until the cursor moves.
    Pressed((f64, f64)),
    /// Where on the pill the cursor holds it, from its centre in logical pixels, and how far from there the
    /// panel was taken. That distance closes while the panel shrinks.
    Dragging { hold: (f64, f64), apart: (f64, f64), since: Instant },
    Settling { from: (f64, f64), since: Instant },
}

/// What is left of a way after some time: slow at both ends. As fast as the page, because the window moves
/// while the panel shrinks inside it.
fn glide(time: Duration) -> f64 {
    let t = time.as_secs_f64() * 17.3;
    (1.0 + t) * (-t).exp()
}

pub struct Island {
    pub view: View,
    pub place: Place,
    pub screen: Screen,
    /// Centre of the pill and of the window in screen pixels.
    pub center: (f64, f64),
    /// Centre of the open panel, from there in logical pixels.
    pub panel: (f64, f64),
    /// How long and how thick the pill is, as measured by the page.
    pub pill: (f64, f64),
    motion: Motion,
    dwell: Option<Instant>,
    left: Option<Instant>,
    entered: bool,
    opened: Instant,
    was_down: bool,
    /// Where the cursor was last seen on the island, if it was there a moment ago.
    over: Option<(f64, f64)>,
    /// The button that is down went down on the island.
    held: bool,
    /// Just dropped, or closed by the shortcut: it stays a pill until the cursor has left it.
    stay: bool,
}

impl Island {
    pub fn new(place: Place, screen: Screen, now: Instant) -> Island {
        let mut island = Island {
            view: View::Hidden,
            place,
            screen,
            center: (0.0, 0.0),
            panel: (0.0, 0.0),
            pill: (120.0, 44.0),
            motion: Motion::Rest,
            dwell: None,
            left: None,
            entered: false,
            opened: now,
            was_down: false,
            over: None,
            held: false,
            stay: false,
        };
        island.move_to(place, screen);
        island
    }

    pub fn pressed(&self) -> bool {
        matches!(self.motion, Motion::Pressed(_))
    }

    pub fn dragging(&self) -> bool {
        matches!(self.motion, Motion::Dragging { .. })
    }

    /// Being dragged or gliding to its place.
    pub fn moving(&self) -> bool {
        matches!(self.motion, Motion::Dragging { .. } | Motion::Settling { .. })
    }

    fn pill_rect(&self) -> Rect {
        Rect::around(self.center, self.place.pill(self.pill), self.screen.scale)
    }

    /// What is seen of it: the panel or the pill.
    fn body(&self) -> Rect {
        let s = self.screen.scale;
        if self.view == View::Open {
            Rect::around((self.center.0 + self.panel.0 * s, self.center.1 + self.panel.1 * s), PANEL, s)
        } else {
            self.pill_rect()
        }
    }

    /// Whether a click here is meant for the island, not for what lies behind it or its shadow.
    pub fn takes(&self, p: (f64, f64), button: bool) -> bool {
        match (&self.motion, self.view) {
            (Motion::Pressed(_) | Motion::Dragging { .. }, _) => true,
            (_, View::Open) => self.body().has(p),
            // What is dragged over the pill from elsewhere goes to the window behind it.
            (_, View::Pill) => self.body().has(p) && (!button || self.held),
            (_, View::Hidden) => false,
        }
    }

    pub fn move_to(&mut self, place: Place, screen: Screen) {
        self.place = place;
        self.screen = screen;
        self.center = place.center(self.pill, &screen);
        // The panel covers the pill and keeps to the screen. It begins at a whole pixel, or its text gets blurred.
        let to = place.fit(self.center, PANEL, &screen);
        let from = |way: f64, room: f64| ((room * screen.scale + way).round() - room * screen.scale) / screen.scale;
        self.panel = (from(to.0 - self.center.0, (WINDOW.0 - PANEL.0) / 2.0), from(to.1 - self.center.1, (WINDOW.1 - PANEL.1) / 2.0));
        self.motion = Motion::Rest;
    }

    /// Returns true when the island was just dropped at a new place.
    pub fn step(&mut self, now: Instant, i: &Input) -> bool {
        let pressed = i.button && !self.was_down;
        self.was_down = i.button;
        // A quick hand may have left the pill again before the button is seen to be down.
        let on = if self.body().has(i.cursor) { Some(i.cursor) } else { None };
        let over = std::mem::replace(&mut self.over, on);
        let taken = on.or(over).filter(|_| pressed && i.on_island);
        self.held = i.button && (self.held || taken.is_some());
        match self.motion {
            Motion::Dragging { hold, apart, since } => {
                let (s, k) = (i.here.scale, glide(now - since));
                self.screen = i.here;
                self.center = (i.cursor.0 - (hold.0 + apart.0 * k) * s, i.cursor.1 - (hold.1 + apart.1 * k) * s);
                if i.button {
                    return false;
                }
                let c = (i.cursor.0 - hold.0 * s, i.cursor.1 - hold.1 * s);
                self.place = self.place.dropped(c, self.pill, &i.here);
                self.motion = Motion::Settling { from: self.center, since: now };
                self.stay = true;
                return true;
            }
            Motion::Pressed(at) => {
                let s = self.screen.scale;
                if !i.button {
                    // It may have been caught on its way.
                    self.motion = if self.view == View::Open { Motion::Rest } else { Motion::Settling { from: self.center, since: now } };
                } else if (i.cursor.0 - at.0).hypot(i.cursor.1 - at.1) >= DRAG_START * s {
                    // Small, it is easy to find a place for. Taken beside the pill, its middle comes to the cursor.
                    self.view = View::Pill;
                    let grab = ((at.0 - self.center.0) / s, (at.1 - self.center.1) / s);
                    let (hold, apart) = if self.pill_rect().has(at) { (grab, (0.0, 0.0)) } else { ((0.0, 0.0), grab) };
                    self.motion = Motion::Dragging { hold, apart, since: now };
                }
                return false;
            }
            Motion::Settling { .. } | Motion::Rest => {}
        }
        if let Some(at) = taken.filter(|_| i.left_button) {
            self.motion = Motion::Pressed(at);
        } else if self.view == View::Open {
            self.step_open(now, i);
        } else {
            self.step_closed(now, i);
        }
        false
    }

    fn step_open(&mut self, now: Instant, i: &Input) {
        // The panel plus the strip between it and its edge.
        let (mut hover, a) = (self.body(), self.screen.area);
        match self.place.edge {
            Edge::Top => hover.top = a.top,
            Edge::Bottom => hover.bottom = a.bottom,
            Edge::Left => hover.left = a.left,
            Edge::Right => hover.right = a.right,
            Edge::Free => {}
        }
        let mut close = i.toggled;
        // A long column is longer than the panel is high.
        if i.menu || hover.has(i.cursor) || self.pill_rect().has(i.cursor) {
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
            self.stay = i.toggled;
            // What is in the pill may have changed how long it is.
            if self.center != self.place.center(self.pill, &self.screen) {
                self.motion = Motion::Settling { from: self.center, since: now };
            }
        }
    }

    fn resting(&self, i: &Input) -> View {
        if i.home_covered || i.idle && !self.stay { View::Hidden } else { View::Pill }
    }

    fn step_closed(&mut self, now: Instant, i: &Input) {
        // What is in the pill changes how long it is.
        let to = self.place.center(self.pill, &self.screen);
        self.center = to;
        if let Motion::Settling { from, since } = self.motion {
            let k = glide(now - since);
            if (from.0 - to.0).hypot(from.1 - to.1) * k < 0.5 {
                self.motion = Motion::Rest;
            } else {
                self.center = (to.0 + (from.0 - to.0) * k, to.1 + (from.1 - to.1) * k);
            }
        }
        // Only the pill itself opens it. The edge of a screen does not: the cursor goes there for close buttons and tabs.
        let on_pill = self.view == View::Pill && self.body().has(i.cursor);
        // After a quick throw the pill is still on its way to the cursor.
        self.stay &= on_pill || self.moving();
        let mut open = i.toggled;
        // Dragging something else over the pill must not open the island.
        if on_pill && !self.stay && !i.button && !i.menu {
            open |= now - *self.dwell.get_or_insert(now) >= PILL_DWELL;
        } else {
            self.dwell = None;
        }
        if open {
            // The shortcut brings an attached island to the screen in use.
            self.move_to(self.place, if self.place.edge == Edge::Free { self.screen } else { i.here });
            self.view = View::Open;
            (self.dwell, self.left, self.entered, self.opened, self.stay) = (None, None, false, now, false);
        } else {
            self.view = self.resting(i);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const PILL: (f64, f64) = (200.0, 44.0);

    fn screen(left: f64, w: f64, h: f64, scale: f64) -> Screen {
        let area = Rect { left, top: 0.0, right: left + w, bottom: h };
        Screen { area, work: Rect { bottom: h - 48.0 * scale, ..area }, scale, gap: GAP }
    }

    /// Two screens side by side, like a desk with a wide main screen on the left.
    struct Desk {
        isl: Island,
        now: Instant,
        input: Input,
        screens: [Screen; 2],
        /// Clicks do not pass through.
        taken: bool,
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
            let mut d = Desk { isl: Island::new(Place::default(), a, now), now, input, screens: [a, b], taken: false, dropped: 0 };
            d.wait(50);
            d
        }

        fn wait(&mut self, ms: u64) {
            for _ in 0..ms.div_ceil(10) {
                self.now += Duration::from_millis(10);
                let i = &mut self.input;
                i.here = self.screens[(i.cursor.0 >= 5120.0) as usize];
                i.on_island = self.taken;
                self.dropped += self.isl.step(self.now, i) as usize;
                self.taken = self.isl.takes(i.cursor, i.button);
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

        /// The middle of what is seen of it.
        fn middle(&self) -> (f64, f64) {
            let r = self.isl.body();
            ((r.left + r.right) / 2.0, (r.top + r.bottom) / 2.0)
        }

        /// Open, grab the middle of the panel and let go of the pill at (x, y).
        fn drag(&mut self, x: f64, y: f64) {
            if self.isl.view != View::Open {
                self.toggle();
            }
            let c = self.middle();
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
        d.drag(3966.0, 60.0);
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
            (1500.0, 60.0, (1500.0, 36.0), (1600.0, 36.0)),
            (5060.0, 700.0, (5084.0, 750.0), (5000.0, 700.0)),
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
        let (home, c) = (d.isl.center, d.middle());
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
        assert_eq!((d.isl.center, d.dropped), (home, 0));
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
    fn closed_by_the_shortcut_it_stays_closed_under_the_cursor() {
        let mut d = Desk::new();
        assert_eq!(d.at(2560.0, 36.0, 400), View::Open);
        d.toggle();
        assert_eq!(d.at(2560.0, 36.0, 1000), View::Pill);
        assert_eq!(d.at(2560.0, 600.0, 100), View::Pill);
        assert_eq!(d.at(2560.0, 36.0, 400), View::Open);
        // Where it goes away while nothing is going on, it still does.
        d.input.idle = true;
        d.toggle();
        assert_eq!(d.isl.view, View::Hidden);
        assert_eq!(d.at(2560.0, 36.0, 1000), View::Hidden);
    }

    #[test]
    fn clicks_beside_the_panel_are_not_for_it() {
        let mut d = Desk::new();
        let (x, y) = d.isl.center;
        assert!(d.isl.takes((x + 59.0, y), false) && !d.isl.takes((x + 62.0, y), false) && !d.isl.takes((x, y + 30.0), false));
        d.toggle();
        let (x, y) = d.middle();
        assert!(d.isl.takes((x + 339.0, y), false) && !d.isl.takes((x + 345.0, y), false) && !d.isl.takes((x, y + 100.0), false));
        // Except while it is dragged: the cursor may get ahead of it.
        d.at(x, y, 30);
        d.input.button = true;
        d.wait(20);
        d.at(x + 50.0, y, 10);
        assert!(d.isl.takes((x + 900.0, y), true));
    }

    #[test]
    fn it_keeps_clear_of_a_taskbar_on_any_side() {
        let mut s = screen(0.0, 2000.0, 1000.0, 1.0);
        s.work = Rect { left: 60.0, top: 50.0, right: 1930.0, bottom: 920.0 };
        for (edge, center) in [(Edge::Top, (1000.0, 162.0)), (Edge::Bottom, (1000.0, 808.0)),
                               (Edge::Left, (414.0, 500.0)), (Edge::Right, (1576.0, 500.0))] {
            let place = Place { edge, x: 0.5, y: 0.5 };
            assert_eq!(place.fit((1000.0, 500.0), PANEL, &s), center);
            assert_eq!(place.dropped(place.center(PILL, &s), PILL, &s).edge, edge);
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
            assert_eq!(Place { edge, x: 0.5, y: 0.5 }.fit((1000.0, 500.0), PANEL, &s), center);
        }
        // Along the edge it still keeps clear of the corners.
        assert_eq!(Place { edge: Edge::Top, x: 0.0, y: 0.0 }.center((120.0, 36.0), &s), (74.0, 18.0));
        assert_eq!(Place::default().center((120.0, 36.0), &s), (1000.0, 18.0));
    }

    #[test]
    fn a_click_does_not_move_it() {
        let mut d = Desk::new();
        let c = d.isl.center;
        for view in [View::Pill, View::Open] {
            d.at(c.0, c.1, 50);
            d.input.button = true;
            d.at(c.0 + 3.0, c.1, 100);
            d.input.button = false;
            d.wait(50);
            assert_eq!((d.isl.center, d.dropped, d.isl.view), (c, 0, view));
            d.wait(300);
        }
    }

    #[test]
    fn dropped_near_each_edge_it_attaches_there() {
        // Drop point, edge, where the pill is and where the panel opens.
        for (x, y, edge, pill, panel) in [
            (100.0, 700.0, Edge::Left, (36.0, 700.0), (354.0, 700.0)),
            (5060.0, 700.0, Edge::Right, (5084.0, 700.0), (4766.0, 700.0)),
            (1500.0, 1330.0, Edge::Bottom, (1500.0, 1356.0), (1500.0, 1280.0)),
            (1500.0, 60.0, Edge::Top, (1500.0, 36.0), (1500.0, 112.0)),
        ] {
            let mut d = Desk::new();
            d.drag(x, y);
            assert_eq!((d.isl.place.edge, d.isl.center, d.dropped), (edge, pill, 1));
            assert_eq!(d.at(2600.0, 600.0, 600), View::Pill, "{edge:?}");
            assert_eq!(d.at(pill.0, pill.1, 500), View::Open, "{edge:?}");
            assert_eq!((d.isl.center, d.middle()), (pill, panel));
        }
    }

    #[test]
    fn the_pill_can_be_dragged_before_it_opens() {
        let mut d = Desk::new();
        // Taken near its end, it hangs there.
        d.at(2600.0, 40.0, 50);
        d.input.button = true;
        d.wait(500);
        assert_eq!(d.at(2000.0, 604.0, 10), View::Pill);
        assert!(d.isl.dragging());
        d.wait(10);
        assert_eq!(d.isl.center, (1960.0, 600.0));
        d.input.button = false;
        // Under the cursor it stays small, so that it can be seen where it is and moved again.
        d.wait(3000);
        assert_eq!((d.isl.view, d.isl.center, d.dropped), (View::Pill, (1960.0, 600.0), 1));
        d.input.button = true;
        d.wait(20);
        d.at(2010.0, 604.0, 30);
        d.input.button = false;
        d.wait(3000);
        assert_eq!((d.isl.view, d.isl.center, d.dropped), (View::Pill, (1970.0, 600.0), 2));
        // Once the cursor has been away, it opens as usual.
        assert_eq!(d.at(1970.0, 700.0, 50), View::Pill);
        assert_eq!(d.at(1970.0, 600.0, 300), View::Open);
    }

    #[test]
    fn a_quick_hand_can_take_the_pill() {
        // The next look at the cursor finds it beside the pill, with the button down.
        let mut d = Desk::new();
        d.at(2560.0, 50.0, 20);
        d.input.button = true;
        d.at(2560.0, 70.0, 10);
        d.at(2560.0, 414.0, 20);
        assert_eq!((d.isl.dragging(), d.isl.center), (true, (2560.0, 400.0)));
        // While it glides to its edge it can be caught.
        d.at(2560.0, 80.0, 30);
        d.input.button = false;
        d.wait(80);
        let (x, y) = d.isl.center;
        assert!(d.isl.moving() && y > 37.0 && y < 66.0, "{y}");
        d.at(x, y, 10);
        d.input.button = true;
        d.wait(100);
        let caught = d.isl.center;
        d.input.button = false;
        d.wait(10);
        assert!((d.isl.center.1 - caught.1).abs() < 1.0);
        d.wait(500);
        assert_eq!((d.isl.center, d.isl.view, d.dropped), ((2560.0, 36.0), View::Pill, 1));
        // A click beside it is none of its business.
        d.at(2560.0, 600.0, 50);
        d.input.button = true;
        d.at(2560.0, 700.0, 50);
        assert!(!d.isl.moving() && !d.taken);
    }

    #[test]
    fn just_dropped_it_still_gives_way_to_a_full_screen() {
        let mut d = Desk::new();
        d.drag(2000.0, 700.0);
        d.input.idle = true;
        assert_eq!(d.at(2000.0, 700.0, 500), View::Pill);
        assert_eq!(d.at(2000.0, 900.0, 50), View::Hidden);
        d.input.idle = false;
        d.wait(50);
        d.drag(2100.0, 700.0);
        d.input.home_covered = true;
        assert_eq!(d.at(2100.0, 700.0, 50), View::Hidden);
    }

    #[test]
    fn it_does_not_jump_when_it_got_longer_while_it_was_open() {
        let mut d = Desk::new();
        d.isl.move_to(Place { edge: Edge::Top, x: 0.0, y: 0.0 }, d.screens[0]);
        assert_eq!(d.at(60.0, 36.0, 400), View::Open);
        d.isl.pill.0 = 220.0;
        assert_eq!(d.at(60.0, 700.0, 300), View::Open);
        let (mut last, mut worst) = (d.isl.center.0, 0.0f64);
        for _ in 0..80 {
            d.wait(10);
            worst = worst.max((d.isl.center.0 - last).abs());
            last = d.isl.center.0;
        }
        assert!(worst > 0.0 && worst < 5.0, "{worst}");
        assert_eq!((d.isl.view, d.isl.center), (View::Pill, (124.0, 36.0)));
    }

    #[test]
    fn the_end_of_a_long_column_keeps_the_panel_open() {
        let mut d = Desk::new();
        d.isl.pill.0 = 280.0;
        d.isl.move_to(Place { edge: Edge::Left, x: 0.0, y: 0.5 }, d.screens[0]);
        assert_eq!(d.at(36.0, 590.0, 400), View::Open);
        assert!(!d.isl.body().has((36.0, 590.0)));
        assert_eq!(d.at(36.0, 590.0, 9000), View::Open);
        assert_eq!(d.at(36.0, 500.0, 500), View::Pill);
    }

    #[test]
    fn dragging_the_panel_makes_it_small() {
        let mut d = Desk::new();
        d.toggle();
        // Taken far from the pill, which is at (2560, 36), its middle comes to the cursor.
        d.at(2860.0, 180.0, 30);
        d.input.button = true;
        d.wait(20);
        assert_eq!(d.at(2860.0, 190.0, 20), View::Pill);
        let far = (d.isl.center.0 - 2860.0).abs();
        assert!((200.0..310.0).contains(&far), "{far}");
        d.at(2860.0, 500.0, 600);
        assert!((d.isl.center.0 - 2860.0).hypot(d.isl.center.1 - 500.0) < 0.5);
        d.input.button = false;
        assert_eq!(d.at(2860.0, 500.0, 2000), View::Pill);
        // Taken where the pill was, it is the pill that is held.
        let mut d = Desk::new();
        assert_eq!(d.at(2590.0, 40.0, 400), View::Open);
        d.input.button = true;
        d.wait(20);
        d.at(2590.0, 404.0, 30);
        assert_eq!((d.isl.view, d.isl.center), (View::Pill, (2560.0, 400.0)));
    }

    #[test]
    fn what_is_dragged_over_the_pill_goes_to_the_window_behind() {
        let mut d = Desk::new();
        d.input.button = true;
        assert_eq!(d.at(2560.0, 36.0, 500), View::Pill);
        assert!(!d.taken && !d.isl.moving());
        d.input.button = false;
        d.wait(10);
        assert!(d.taken);
    }

    #[test]
    fn the_right_button_opens_the_menu_of_the_pill_too() {
        let mut d = Desk::new();
        d.at(2560.0, 36.0, 50);
        (d.input.button, d.input.left_button) = (true, false);
        d.at(2580.0, 36.0, 500);
        assert!(d.taken && !d.isl.moving());
        d.input.button = false;
        d.wait(50);
        d.input.menu = true;
        d.wait(3000);
        assert_eq!((d.isl.view, d.dropped), (View::Pill, 0));
    }

    #[test]
    fn on_a_small_screen_the_pill_goes_into_every_corner_and_the_panel_fits() {
        let mut s = screen(0.0, 1920.0, 1080.0, 1.5);
        s.gap = 0.0;
        for (s, edge) in [(screen(0.0, 1920.0, 1080.0, 1.5), GAP), (s, 0.0)] {
            for (x, y) in [(200.0, 30.0), (1720.0, 30.0), (200.0, 990.0), (1720.0, 990.0), (30.0, 200.0), (1890.0, 200.0), (30.0, 800.0), (1890.0, 800.0)] {
                let place = Place::default().dropped((x, y), PILL, &s);
                assert!([0.0, 1.0].contains(&place.x) && [0.0, 1.0].contains(&place.y), "{place:?}");
                let mut d = Desk::new();
                (d.screens, d.isl.pill) = ([s; 2], PILL);
                d.isl.move_to(place, s);
                // It gets longer while it is there.
                for length in [PILL.0, 260.0] {
                    d.isl.pill.0 = length;
                    d.wait(20);
                    let (r, w) = (d.isl.body(), s.work);
                    let gaps = [r.left.min(w.right - r.right), r.top.min(w.bottom - r.bottom)];
                    let (at, along) = if matches!(place.edge, Edge::Top | Edge::Bottom) { (gaps[1], gaps[0]) } else { (gaps[0], gaps[1]) };
                    assert_eq!((at, along), (edge * 1.5, GAP * 1.5), "{place:?} {length}");
                    d.toggle();
                    let p = d.isl.body();
                    assert!(p.has(d.isl.center) && p.left <= r.left && p.right >= r.right, "{p:?} {r:?}");
                    assert!(p.left >= 0.0 && p.right <= 1920.0 && p.top >= 0.0 && p.bottom <= w.bottom, "{p:?}");
                    d.toggle();
                }
            }
        }
    }

    #[test]
    fn the_panel_begins_at_a_whole_pixel() {
        for scale in [1.0, 1.25, 1.5, 1.75, 1.25 * 0.85, 1.5 * 1.2] {
            let s = screen(0.0, 2560.0, 1440.0, scale);
            for x in [0.0, 0.123, 0.5, 0.9] {
                let isl = Island::new(Place { x, ..Place::default() }, s, Instant::now());
                for (at, window, panel) in [(isl.panel.0, WINDOW.0, PANEL.0), (isl.panel.1, WINDOW.1, PANEL.1)] {
                    let start = ((window - panel) / 2.0 + at) * scale;
                    assert!((start - start.round()).abs() < 1e-6, "{scale} {start}");
                }
            }
        }
    }

    #[test]
    fn the_window_has_room_for_the_panel_on_every_side() {
        for edge in Edge::ALL {
            for x in [0.0, 0.5, 1.0] {
                for y in [0.0, 0.5, 1.0] {
                    for length in [44.0, 200.0, 680.0] {
                        let s = Screen { gap: 0.0, ..screen(0.0, 1000.0, 700.0, 1.0) };
                        let mut isl = Island::new(Place { edge: edge.0, x, y }, s, Instant::now());
                        isl.pill = (length, 36.0);
                        isl.move_to(isl.place, s);
                        let (w, h) = (WINDOW.0 / 2.0 - PANEL.0 / 2.0 - MARGIN, WINDOW.1 / 2.0 - PANEL.1 / 2.0 - MARGIN);
                        assert!(isl.panel.0.abs() <= w && isl.panel.1.abs() <= h, "{edge:?} {:?}", isl.panel);
                    }
                }
            }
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
        d.drag(7600.0, 700.0);
        assert_eq!(d.isl.place.edge, Edge::Right);
        assert_eq!(d.isl.screen, d.screens[1]);
        assert_eq!(d.isl.center, (7680.0 - (22.0 + 14.0) * 1.5, 700.0));
        assert_eq!(d.at(900.0, 700.0, 600), View::Pill);
    }
}
