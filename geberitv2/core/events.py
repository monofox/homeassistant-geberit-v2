class BaseEvent:
    pass


class ConnectionEvent(BaseEvent):
    
    def __init__(self, connected: bool=False):
        super().__init__()
        self.connected = connected
