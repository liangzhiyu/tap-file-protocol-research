"""tapfile: a production-oriented file protocol for heterogeneous LLM agents."""

from .protocol import Message, MessageNotFound, Receipt, TapComms, parse_message_file, parse_receipt_file

__version__ = "0.2.0"

__all__ = [
    "Message",
    "MessageNotFound",
    "Receipt",
    "TapComms",
    "parse_message_file",
    "parse_receipt_file",
]
