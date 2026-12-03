# s2v helpers API for custom scenes. `from s2v.helpers import *` also re-exports all of manim.
from contextlib import contextmanager
from typing import Iterator
from manim import Animation, Mobject, MovingCameraScene

class TimingError(Exception): ...

class S2VScene(MovingCameraScene):
    palette: "Roles"     # self.palette.text / muted / accent1..accent5 / highlight / background -> ManimColor
    sizes: "Roles"       # self.sizes.title / body / equation / label / caption -> font size
    @contextmanager
    def beat(self, i: int) -> Iterator[None]:
        """Enter beat i (0-based, once each, in order). Pads to the beat's audio length; TimingError on overrun."""
    def play(self, *anims: Animation, run_time: float | None = None) -> None:
        """Inside a beat only. Run time is compressed to what is left of the beat (min 0.2 s)."""
    def wait(self, duration: float = 1.0) -> None:
        """Inside a beat only; capped at the time left in the beat."""
    def fit(self, *anims: Animation, share: float = 0.5) -> None:
        """Play using `share` of the remaining beat time."""
    def remaining(self) -> float:
        """Seconds left in the current beat."""
    def register(self, id: str, mob: Mobject, role: str | None = "body", kind: str = "shape") -> Mobject:
        """Name an object for lint, continuity and review. Builders below register for you."""
    def obj(self, id: str) -> Mobject: ...
    def text(self, id: str, s: str, role: str = "body", color: str = "text", mono: bool = False) -> Mobject:
        """Text in the style font and size; inline maths as $...$."""
    def eq(self, id: str, latex: str, parts: list | None = None, role: str = "equation", color: str = "text") -> Mobject:
        """MathTex. parts: [(id, tex), ...] or a list of ids (split at top-level =,+,-). Then eq["part_id"]."""
    def bullets(self, id: str, items: list[dict], title: str | None = None, anchor: str = "body") -> Mobject:
        """items: [{"id", "text", "level": 0|1}]; each item registered by its id."""
    def slide_image(self, id: str, path: str, anchor: str = "full") -> Mobject: ...
    def axes(self, id: str, x_range: list, y_range: list, x_label: str | None = None, y_label: str | None = None,
             anchor: str = "body") -> Mobject:
        """VGroup(axes, tick labels); the Axes object is `.._s2v_axes` (use ax.c2p, ax.plot)."""
    def label(self, target: Mobject, s: str, dir=..., id: str | None = None) -> Mobject: ...
    def highlight(self, target: Mobject, style: str = "box", color: str = "highlight", label: str | None = None) -> Animation:
        """style: box | underline | color. Returns an animation to play."""
    def place(self, mob: Mobject, anchor: str) -> Mobject:
        """Centre mob in an anchor: title | body | left | right | caption | full."""
    def fit_to(self, mob: Mobject, anchor: str, grow: bool = False) -> Mobject:
        """Scale down (or up with grow) to fit an anchor, then centre it there."""
    def camera_to(self, move: str, target: str | Mobject | None = None, run_time: float | None = None) -> None:
        """WIDE | CLOSE-UP | PUSH IN | PULL BACK | PAN | CUT. Frame width never below 5 units."""
    def import_object(self, scene: str, id: str) -> Mobject:
        """An object kept by an earlier scene and listed in this spec's continuity.uses."""
