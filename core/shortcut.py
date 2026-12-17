"""Windows shortcut names shared by settings, recorder and listener."""

from dataclasses import dataclass

MODS = {"ctrl": 2, "alt": 1, "shift": 4, "win": 8}
MOD_KEYS = {"ctrl": (162, 163), "alt": (164, 165), "shift": (160, 161), "win": (91, 92)}
MOD_BY_VK = {vk: name for name, pair in MOD_KEYS.items() for vk in pair}
MOD_BY_VK.update({16: "shift", 17: "ctrl", 18: "alt"})
KEYS = {
    "backspace": 8,
    "tab": 9,
    "enter": 13,
    "pause": 19,
    "caps_lock": 20,
    "space": 32,
    "page_up": 33,
    "page_down": 34,
    "end": 35,
    "home": 36,
    "left": 37,
    "up": 38,
    "right": 39,
    "down": 40,
    "print_screen": 44,
    "insert": 45,
    "delete": 46,
    "menu": 93,
    "num_lock": 144,
    "scroll_lock": 145,
    **{chr(i).lower(): i for i in [*range(48, 58), *range(65, 91)]},
    **{f"f{i}": 111 + i for i in range(1, 25)},
    **{f"num{i}": 96 + i for i in range(10)},
    **dict(
        zip(("num*", "num_add", "separator", "num-", "num.", "num/"), range(106, 112))
    ),
    **dict(
        zip(
            (
                ";",
                "=",
                ",",
                "-",
                ".",
                "/",
                "grave",
                "[",
                "backslash",
                "]",
                "'",
                "oem102",
            ),
            (186, 187, 188, 189, 190, 191, 192, 219, 220, 221, 222, 226),
        )
    ),
}
NAMES = {vk: name for name, vk in KEYS.items()}


@dataclass(frozen=True)
class Shortcut:
    vk: int
    mask: int = 0

    @classmethod
    def parse(cls, value):
        *mods, key = value.lower().split("+")
        if (
            key not in KEYS
            or len(set(mods)) != len(mods)
            or not all(m in MODS for m in mods)
        ):
            raise ValueError("请使用单键或修饰键加一个主键，Esc 用于取消")
        return cls(KEYS[key], sum(MODS[m] for m in mods))

    @property
    def modifiers(self):
        return [name for name, flag in MODS.items() if self.mask & flag]

    @property
    def name(self):
        return "+".join([*self.modifiers, NAMES[self.vk]])

    @property
    def label(self):
        key = NAMES[self.vk]
        title = "CapsLock" if key == "caps_lock" else key.replace("_", " ").title()
        return " + ".join([*(m.title() for m in self.modifiers), title])
