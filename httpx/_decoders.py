"""
Handlers for Content-Encoding.

See: https://developer.mozilla.org/en-US/docs/Web/HTTP/Headers/Content-Encoding
"""

from __future__ import annotations

import codecs
import io
import typing
import zlib

from ._exceptions import DecodingError

# Brotli support is optional
try:
    # The C bindings in `brotli` are recommended for CPython.
    import brotli
except ImportError:  # pragma: no cover
    try:
        # The CFFI bindings in `brotlicffi` are recommended for PyPy
        # and other environments.
        import brotlicffi as brotli
    except ImportError:
        brotli = None


# Zstandard support is optional
try:
    import zstandard
except ImportError:  # pragma: no cover
    zstandard = None  # type: ignore

MAX_CONTENT_ENCODINGS = 5
DEFAULT_DECODE_CHUNK_SIZE = 65_536
MAX_DECOMPRESSED_SIZE = 64 * 1024 * 1024
_FEED_SLICE_SIZE = 4_096


def _validate_max_length(max_length: int | None) -> None:
    if max_length is not None and max_length <= 0:
        raise ValueError("max_length must be a positive integer.")


def _drain_bounded(
    initial: bytes,
    step_fn: typing.Callable[[int], bytes],
    has_more_fn: typing.Callable[[], bool],
) -> bytes:
    parts: list[bytes] = []
    total = len(initial)
    if total > MAX_DECOMPRESSED_SIZE:
        raise DecodingError("Decompressed content exceeds maximum allowed size.")
    if initial:
        parts.append(initial)
    while has_more_fn():
        chunk = step_fn(DEFAULT_DECODE_CHUNK_SIZE)
        total += len(chunk)
        if total > MAX_DECOMPRESSED_SIZE:
            raise DecodingError("Decompressed content exceeds maximum allowed size.")
        if chunk:
            parts.append(chunk)
    return b"".join(parts)


class ContentDecoder:
    @property
    def has_unconsumed_data(self) -> bool:
        return False  # pragma: no cover

    def decode(self, data: bytes, max_length: int | None = None) -> bytes:
        raise NotImplementedError()  # pragma: no cover

    def flush(self) -> bytes:
        raise NotImplementedError()  # pragma: no cover


class IdentityDecoder(ContentDecoder):
    """
    Handle unencoded data.
    """

    def __init__(self) -> None:
        self._unconsumed = b""

    @property
    def has_unconsumed_data(self) -> bool:
        return bool(self._unconsumed)

    def decode(self, data: bytes, max_length: int | None = None) -> bytes:
        _validate_max_length(max_length)
        if max_length is None:
            if not self._unconsumed:
                return data
            combined = self._unconsumed + data
            self._unconsumed = b""
            return combined

        combined = self._unconsumed + data if self._unconsumed else data
        out = combined[:max_length]
        self._unconsumed = combined[max_length:]
        return out

    def flush(self) -> bytes:
        if not self._unconsumed:
            return b""
        out = self._unconsumed
        self._unconsumed = b""
        return out


class DeflateDecoder(ContentDecoder):
    """
    Handle 'deflate' decoding.

    See: https://stackoverflow.com/questions/1838699
    """

    def __init__(self) -> None:
        self.first_attempt = True
        self.decompressor = zlib.decompressobj()

    @property
    def has_unconsumed_data(self) -> bool:
        return bool(self.decompressor.unconsumed_tail)

    def _decode_step(self, data: bytes, max_length: int) -> bytes:
        tail = self.decompressor.unconsumed_tail
        buf = (tail + data) if (tail and data) else (data or tail)
        if not buf:
            return b""
        was_first_attempt = self.first_attempt
        self.first_attempt = False
        try:
            return self.decompressor.decompress(buf, max_length)
        except zlib.error as exc:
            if was_first_attempt:
                self.decompressor = zlib.decompressobj(-zlib.MAX_WBITS)
                try:
                    return self.decompressor.decompress(buf, max_length)
                except zlib.error as inner_exc:
                    raise DecodingError(str(inner_exc)) from inner_exc
            raise DecodingError(str(exc)) from exc

    def decode(self, data: bytes, max_length: int | None = None) -> bytes:
        _validate_max_length(max_length)
        if max_length is not None:
            return self._decode_step(data, max_length)
        first = self._decode_step(data, DEFAULT_DECODE_CHUNK_SIZE)
        return _drain_bounded(
            first,
            lambda n: self._decode_step(b"", n),
            lambda: self.has_unconsumed_data,
        )

    def flush(self) -> bytes:
        drained = _drain_bounded(
            b"",
            lambda n: self._decode_step(b"", n),
            lambda: self.has_unconsumed_data,
        )
        try:
            tail = self.decompressor.flush(DEFAULT_DECODE_CHUNK_SIZE)
        except zlib.error as exc:  # pragma: no cover
            raise DecodingError(str(exc)) from exc
        if len(drained) + len(tail) > MAX_DECOMPRESSED_SIZE:  # pragma: no cover
            raise DecodingError("Decompressed content exceeds maximum allowed size.")
        return drained + tail if drained else tail


class GZipDecoder(ContentDecoder):
    """
    Handle 'gzip' decoding.

    See: https://stackoverflow.com/questions/1838699
    """

    def __init__(self) -> None:
        self.decompressor = zlib.decompressobj(zlib.MAX_WBITS | 16)

    @property
    def has_unconsumed_data(self) -> bool:
        return bool(self.decompressor.unconsumed_tail)

    def _decode_step(self, data: bytes, max_length: int) -> bytes:
        tail = self.decompressor.unconsumed_tail
        buf = (tail + data) if (tail and data) else (data or tail)
        if not buf:
            return b""
        try:
            return self.decompressor.decompress(buf, max_length)
        except zlib.error as exc:
            raise DecodingError(str(exc)) from exc

    def decode(self, data: bytes, max_length: int | None = None) -> bytes:
        _validate_max_length(max_length)
        if max_length is not None:
            return self._decode_step(data, max_length)
        first = self._decode_step(data, DEFAULT_DECODE_CHUNK_SIZE)
        return _drain_bounded(
            first,
            lambda n: self._decode_step(b"", n),
            lambda: self.has_unconsumed_data,
        )

    def flush(self) -> bytes:
        drained = _drain_bounded(
            b"",
            lambda n: self._decode_step(b"", n),
            lambda: self.has_unconsumed_data,
        )
        try:
            tail = self.decompressor.flush(DEFAULT_DECODE_CHUNK_SIZE)
        except zlib.error as exc:  # pragma: no cover
            raise DecodingError(str(exc)) from exc
        if len(drained) + len(tail) > MAX_DECOMPRESSED_SIZE:  # pragma: no cover
            raise DecodingError("Decompressed content exceeds maximum allowed size.")
        return drained + tail if drained else tail


class BrotliDecoder(ContentDecoder):
    """
    Handle 'brotli' decoding.

    Requires `pip install brotlipy`. See: https://brotlipy.readthedocs.io/
        or   `pip install brotli`. See https://github.com/google/brotli
    Supports both 'brotlipy' and 'Brotli' packages since they share an import
    name. The top branches are for 'brotlipy' and bottom branches for 'Brotli'
    """

    def __init__(self) -> None:
        if brotli is None:  # pragma: no cover
            raise ImportError(
                "Using 'BrotliDecoder', but neither of the 'brotlicffi' or 'brotli' "
                "packages have been installed. "
                "Make sure to install httpx using `pip install httpx[brotli]`."
            ) from None

        self.decompressor = brotli.Decompressor()
        self.seen_data = False
        self._unconsumed = b""
        self._pending_output = False
        self._supports_limit: bool | None = None
        self._decompress_fn: typing.Callable[..., bytes]
        if hasattr(self.decompressor, "decompress"):
            # The 'brotlicffi' package.
            self._decompress_fn = self.decompressor.decompress  # pragma: no cover
        else:
            # The 'brotli' package.
            self._decompress_fn = self.decompressor.process  # pragma: no cover

    def _can_accept_more_data(self) -> bool:
        fn = getattr(self.decompressor, "can_accept_more_data", None)
        return True if fn is None else bool(fn())

    def _is_finished(self) -> bool:
        fn = getattr(self.decompressor, "is_finished", None)
        return False if fn is None else bool(fn())

    @property
    def has_unconsumed_data(self) -> bool:
        return (
            bool(self._unconsumed)
            or self._pending_output
            or not self._can_accept_more_data()
        )

    def _decode_step(self, data: bytes, max_length: int) -> bytes:
        if data:
            self._unconsumed += data
        if (
            not self._unconsumed
            and not self._pending_output
            and self._can_accept_more_data()
        ):
            return b""
        self.seen_data = True

        try:
            if self._supports_limit is not False:
                try:
                    if not self._can_accept_more_data() or not self._unconsumed:
                        out = self._decompress_fn(b"", output_buffer_limit=max_length)
                    else:
                        feed = self._unconsumed
                        self._unconsumed = b""
                        out = self._decompress_fn(feed, output_buffer_limit=max_length)
                    self._supports_limit = True
                    if out:
                        self._pending_output = not self._is_finished()
                    else:
                        self._pending_output = not self._can_accept_more_data()
                    return out
                except TypeError:  # pragma: no cover
                    self._supports_limit = False
                    self._pending_output = False

            # Fallback for older brotli/brotlicffi releases without output_buffer_limit
            chunks: list[bytes] = []  # pragma: no cover
            produced = 0  # pragma: no cover
            while self._unconsumed and produced < max_length:  # pragma: no cover
                piece = self._unconsumed[:_FEED_SLICE_SIZE]
                self._unconsumed = self._unconsumed[_FEED_SLICE_SIZE:]
                chunk = self._decompress_fn(piece)
                if chunk:
                    chunks.append(chunk)
                    produced += len(chunk)
            return b"".join(chunks)  # pragma: no cover
        except brotli.error as exc:
            raise DecodingError(str(exc)) from exc

    def decode(self, data: bytes, max_length: int | None = None) -> bytes:
        _validate_max_length(max_length)
        if not data and not self.has_unconsumed_data:
            return b""
        if max_length is not None:
            return self._decode_step(data, max_length)
        first = self._decode_step(data, DEFAULT_DECODE_CHUNK_SIZE)
        return _drain_bounded(
            first,
            lambda n: self._decode_step(b"", n),
            lambda: self.has_unconsumed_data,
        )

    def flush(self) -> bytes:
        if not self.seen_data:
            return b""
        drained = _drain_bounded(
            b"",
            lambda n: self._decode_step(b"", n),
            lambda: self.has_unconsumed_data,
        )
        try:
            if hasattr(self.decompressor, "finish"):
                self.decompressor.finish()  # pragma: no cover
            return drained
        except brotli.error as exc:  # pragma: no cover
            raise DecodingError(str(exc)) from exc


class ZStandardDecoder(ContentDecoder):
    """
    Handle 'zstd' RFC 8878 decoding.

    Requires `pip install zstandard`.
    Can be installed as a dependency of httpx using `pip install httpx[zstd]`.
    """

    # inspired by the ZstdDecoder implementation in urllib3
    def __init__(self) -> None:
        if zstandard is None:  # pragma: no cover
            raise ImportError(
                "Using 'ZStandardDecoder', ..."
                "Make sure to install httpx using `pip install httpx[zstd]`."
            ) from None

        self.decompressor = zstandard.ZstdDecompressor().decompressobj()
        self.seen_data = False
        self._unconsumed = b""

    @property
    def has_unconsumed_data(self) -> bool:
        return bool(self._unconsumed)

    def _decode_step(self, data: bytes, max_length: int) -> bytes:
        assert zstandard is not None
        if data:
            self._unconsumed += data
        if not self._unconsumed:
            return b""
        self.seen_data = True
        output = io.BytesIO()
        try:
            while self._unconsumed and output.tell() < max_length:
                piece = self._unconsumed[:_FEED_SLICE_SIZE]
                self._unconsumed = self._unconsumed[_FEED_SLICE_SIZE:]
                output.write(self.decompressor.decompress(piece))
                if self.decompressor.eof:
                    if self.decompressor.unused_data:
                        self._unconsumed = (
                            self.decompressor.unused_data + self._unconsumed
                        )
                    if self._unconsumed:
                        self.decompressor = zstandard.ZstdDecompressor().decompressobj()
        except zstandard.ZstdError as exc:
            raise DecodingError(str(exc)) from exc
        return output.getvalue()

    def decode(self, data: bytes, max_length: int | None = None) -> bytes:
        _validate_max_length(max_length)
        if not data and not self._unconsumed:
            self.seen_data = True
            return b""
        if max_length is not None:
            return self._decode_step(data, max_length)
        first = self._decode_step(data, DEFAULT_DECODE_CHUNK_SIZE)
        return _drain_bounded(
            first,
            lambda n: self._decode_step(b"", n),
            lambda: self.has_unconsumed_data,
        )

    def flush(self) -> bytes:
        if not self.seen_data:
            return b""
        drained = _drain_bounded(
            b"",
            lambda n: self._decode_step(b"", n),
            lambda: self.has_unconsumed_data,
        )
        ret = self.decompressor.flush()  # note: this is a no-op
        if not self.decompressor.eof:
            raise DecodingError("Zstandard data is incomplete")  # pragma: no cover
        tail = bytes(ret)
        if len(drained) + len(tail) > MAX_DECOMPRESSED_SIZE:  # pragma: no cover
            raise DecodingError("Decompressed content exceeds maximum allowed size.")
        return drained + tail if drained else tail


class MultiDecoder(ContentDecoder):
    """
    Handle the case where multiple encodings have been applied.
    """

    def __init__(self, children: typing.Sequence[ContentDecoder]) -> None:
        """
        'children' should be a sequence of decoders in the order in which
        each was applied.
        """
        if len(children) > MAX_CONTENT_ENCODINGS:
            raise DecodingError(
                f"Too many content encodings: {len(children)} "
                f"exceeds maximum of {MAX_CONTENT_ENCODINGS}."
            )
        # Note that we reverse the order for decoding.
        self.children = list(reversed(children))
        self._stage_flushed = [False] * len(self.children)

    @property
    def has_unconsumed_data(self) -> bool:
        return any(child.has_unconsumed_data for child in self.children)

    def _pull_stage(
        self, stage: int, step_size: int, root_input: list[bytes], flushing: bool
    ) -> bytes:
        child = self.children[stage]
        if stage == 0:
            if root_input[0]:
                raw = root_input[0]
                root_input[0] = b""
                out = child.decode(raw, max_length=step_size)
                if out:
                    return out
            while child.has_unconsumed_data:
                out = child.decode(b"", max_length=step_size)
                if out:
                    return out
            if flushing and not self._stage_flushed[0]:
                self._stage_flushed[0] = True
                return child.flush()
            return b""

        while True:
            if child.has_unconsumed_data:
                out = child.decode(b"", max_length=step_size)
                if out:
                    return out
            upstream = self._pull_stage(stage - 1, step_size, root_input, flushing)
            if upstream:
                out = child.decode(upstream, max_length=step_size)
                if out:
                    return out
                continue
            if flushing and not self._stage_flushed[stage]:
                self._stage_flushed[stage] = True
                return child.flush()
            return b""

    def decode(self, data: bytes, max_length: int | None = None) -> bytes:
        _validate_max_length(max_length)
        if not self.children:
            return data
        last = len(self.children) - 1
        root_input = [data]
        if max_length is not None:
            return self._pull_stage(last, max_length, root_input, flushing=False)

        first = self._pull_stage(
            last, DEFAULT_DECODE_CHUNK_SIZE, root_input, flushing=False
        )
        return _drain_bounded(
            first,
            lambda n: self._pull_stage(last, n, root_input, flushing=False),
            lambda: bool(root_input[0]) or self.has_unconsumed_data,
        )

    def flush(self) -> bytes:
        if not self.children:
            return b""
        self._stage_flushed = [False] * len(self.children)
        last = len(self.children) - 1
        root_input = [b""]
        return _drain_bounded(
            b"",
            lambda n: self._pull_stage(last, n, root_input, flushing=True),
            lambda: self.has_unconsumed_data or not all(self._stage_flushed),
        )


class ByteChunker:
    """
    Handles returning byte content in fixed-size chunks.
    """

    def __init__(self, chunk_size: int | None = None) -> None:
        self._buffer = io.BytesIO()
        self._chunk_size = chunk_size

    def decode(self, content: bytes) -> list[bytes]:
        if self._chunk_size is None:
            return [content] if content else []

        self._buffer.write(content)
        if self._buffer.tell() >= self._chunk_size:
            value = self._buffer.getvalue()
            chunks = [
                value[i : i + self._chunk_size]
                for i in range(0, len(value), self._chunk_size)
            ]
            if len(chunks[-1]) == self._chunk_size:
                self._buffer.seek(0)
                self._buffer.truncate()
                return chunks
            else:
                self._buffer.seek(0)
                self._buffer.write(chunks[-1])
                self._buffer.truncate()
                return chunks[:-1]
        else:
            return []

    def flush(self) -> list[bytes]:
        value = self._buffer.getvalue()
        self._buffer.seek(0)
        self._buffer.truncate()
        return [value] if value else []


class TextChunker:
    """
    Handles returning text content in fixed-size chunks.
    """

    def __init__(self, chunk_size: int | None = None) -> None:
        self._buffer = io.StringIO()
        self._chunk_size = chunk_size

    def decode(self, content: str) -> list[str]:
        if self._chunk_size is None:
            return [content] if content else []

        self._buffer.write(content)
        if self._buffer.tell() >= self._chunk_size:
            value = self._buffer.getvalue()
            chunks = [
                value[i : i + self._chunk_size]
                for i in range(0, len(value), self._chunk_size)
            ]
            if len(chunks[-1]) == self._chunk_size:
                self._buffer.seek(0)
                self._buffer.truncate()
                return chunks
            else:
                self._buffer.seek(0)
                self._buffer.write(chunks[-1])
                self._buffer.truncate()
                return chunks[:-1]
        else:
            return []

    def flush(self) -> list[str]:
        value = self._buffer.getvalue()
        self._buffer.seek(0)
        self._buffer.truncate()
        return [value] if value else []


class TextDecoder:
    """
    Handles incrementally decoding bytes into text
    """

    def __init__(self, encoding: str = "utf-8") -> None:
        self.decoder = codecs.getincrementaldecoder(encoding)(errors="replace")

    def decode(self, data: bytes) -> str:
        return self.decoder.decode(data)

    def flush(self) -> str:
        return self.decoder.decode(b"", True)


class LineDecoder:
    """
    Handles incrementally reading lines from text.

    Has the same behaviour as the stdllib splitlines,
    but handling the input iteratively.
    """

    def __init__(self) -> None:
        self.buffer: list[str] = []
        self.trailing_cr: bool = False

    def decode(self, text: str) -> list[str]:
        # See https://docs.python.org/3/library/stdtypes.html#str.splitlines
        NEWLINE_CHARS = "\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"

        # We always push a trailing `\r` into the next decode iteration.
        if self.trailing_cr:
            text = "\r" + text
            self.trailing_cr = False
        if text.endswith("\r"):
            self.trailing_cr = True
            text = text[:-1]

        if not text:
            # NOTE: the edge case input of empty text doesn't occur in practice,
            # because other httpx internals filter out this value
            return []  # pragma: no cover

        trailing_newline = text[-1] in NEWLINE_CHARS
        lines = text.splitlines()

        if len(lines) == 1 and not trailing_newline:
            # No new lines, buffer the input and continue.
            self.buffer.append(lines[0])
            return []

        if self.buffer:
            # Include any existing buffer in the first portion of the
            # splitlines result.
            lines = ["".join(self.buffer) + lines[0]] + lines[1:]
            self.buffer = []

        if not trailing_newline:
            # If the last segment of splitlines is not newline terminated,
            # then drop it from our output and start a new buffer.
            self.buffer = [lines.pop()]

        return lines

    def flush(self) -> list[str]:
        if not self.buffer and not self.trailing_cr:
            return []

        lines = ["".join(self.buffer)]
        self.buffer = []
        self.trailing_cr = False
        return lines


SUPPORTED_DECODERS = {
    "identity": IdentityDecoder,
    "gzip": GZipDecoder,
    "deflate": DeflateDecoder,
    "br": BrotliDecoder,
    "zstd": ZStandardDecoder,
}


if brotli is None:
    SUPPORTED_DECODERS.pop("br")  # pragma: no cover
if zstandard is None:
    SUPPORTED_DECODERS.pop("zstd")  # pragma: no cover
