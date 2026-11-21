"""Safe channel errors shared by HTTP and native transports."""


class ChannelError(RuntimeError):
    def __init__(self, code: str, *, uncertain: bool = False):
        super().__init__(code)
        self.code = code
        self.uncertain = uncertain
