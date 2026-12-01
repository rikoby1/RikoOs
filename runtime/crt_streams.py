"""Buffered streams owned by one guest CRT session."""


class CrtStreams:
    def __init__(self):
        self._open = []

    def register(self, stream):
        if stream.closed or stream in self._open:
            raise ValueError("Expected an open, unregistered guest stream")
        self._open.append(stream)
        return stream

    def close_all(self):
        streams, self._open = self._open, []
        first_error = None
        for stream in streams:
            if stream.closed:
                continue
            for operation in (stream.flush, stream.close):
                try:
                    operation()
                except OSError as error:
                    if first_error is None:
                        first_error = error
        if first_error is not None:
            raise first_error
