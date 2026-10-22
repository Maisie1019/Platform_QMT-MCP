"""Keep native SDK console writes away from the MCP protocol pipe."""

import os
import sys


class DiagnosticStdout:
    def __init__(self, protocol_buffer):
        self.buffer = protocol_buffer

    def write(self, text):
        return sys.stderr.write(text)

    def flush(self):
        return sys.stderr.flush()

    def __getattr__(self, name):
        return getattr(sys.stderr, name)


def isolate_native_stdout():
    """MCP wraps stdout.buffer; Python/native diagnostics use stderr instead."""
    protocol_buffer = os.fdopen(os.dup(sys.stdout.fileno()), 'wb', buffering=0)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout = DiagnosticStdout(protocol_buffer)
