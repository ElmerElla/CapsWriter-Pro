from uuid import uuid4


class ClientState:
    threshold = 0.300
    task = None
    phase = "idle"
    target = None
    result = None
    held = False
    started = 0.0
    released = 0.0

    def begin(self, now):
        if self.held:
            return False
        self.held = True
        self.started = now
        if self.task:
            return False
        self.task = uuid4().hex
        self.target = self.result = None
        self.phase = "pressed"
        return True

    def release(self, now):
        if not self.held:
            return None
        self.held = False
        if now - self.started < self.threshold:
            return "toggle"
        if self.phase in ("pressed", "listening"):
            self.phase = "waiting"
            self.released = now
            return "submit"

    def accept(self, task, text, now):
        if self.phase != "waiting" or task != self.task or now - self.released >= 15:
            return False
        self.phase = "checking"
        self.result = text
        return True

    def reset(self):
        self.task = self.target = self.result = None
        self.phase = "idle"
