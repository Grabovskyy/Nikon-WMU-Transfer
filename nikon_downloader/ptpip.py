"""Transport PTP/IP i operacje PTP potrzebne do odczytu plików z aparatu.

Moduł nie zależy od Qt. Wszystkie metody są blokujące i muszą być
wywoływane z jednego wątku — tego, który jest właścicielem gniazd.
Aplikacja wyłącznie czyta dane: nie ma tu operacji usuwania ani zmiany.
"""

from __future__ import annotations

import logging
import select
import socket
import struct
import time
from dataclasses import dataclass
from enum import IntEnum

from .ptp_data import (
    DeviceInfo,
    ObjectInfo,
    PtpEvent,
    PtpParseError,
    parse_device_info,
    parse_event,
    parse_object_info,
    parse_u32_array,
)

log = logging.getLogger("nikon.ptpip")
packet_log = logging.getLogger("nikon.ptpip.packets")

DEFAULT_HOST = "192.168.1.1"
DEFAULT_PORT = 15740
PROTOCOL_VERSION = 0x00010000
SESSION_ID = 1
DATA_PHASE_NO_DATA_OR_IN = 1
ALL_STORAGES = 0xFFFFFFFF
MAX_PACKET_SIZE = 64 * 1024 * 1024
_HEADER = struct.Struct("<II")


class PacketType(IntEnum):
    INIT_COMMAND_REQUEST = 1
    INIT_COMMAND_ACK = 2
    INIT_EVENT_REQUEST = 3
    INIT_EVENT_ACK = 4
    INIT_FAIL = 5
    OPERATION_REQUEST = 6
    OPERATION_RESPONSE = 7
    EVENT = 8
    START_DATA = 9
    DATA = 10
    CANCEL = 11
    END_DATA = 12
    PROBE_REQUEST = 13
    PROBE_RESPONSE = 14


class OpCode(IntEnum):
    GET_DEVICE_INFO = 0x1001
    OPEN_SESSION = 0x1002
    CLOSE_SESSION = 0x1003
    GET_STORAGE_IDS = 0x1004
    GET_OBJECT_HANDLES = 0x1007
    GET_OBJECT_INFO = 0x1008
    GET_THUMB = 0x100A
    GET_PARTIAL_OBJECT = 0x101B


class ResponseCode(IntEnum):
    OK = 0x2001
    GENERAL_ERROR = 0x2002
    SESSION_NOT_OPEN = 0x2003
    INVALID_TRANSACTION_ID = 0x2004
    OPERATION_NOT_SUPPORTED = 0x2005
    PARAMETER_NOT_SUPPORTED = 0x2006
    INCOMPLETE_TRANSFER = 0x2007
    INVALID_STORAGE_ID = 0x2008
    INVALID_OBJECT_HANDLE = 0x2009
    NO_THUMBNAIL_PRESENT = 0x2010
    STORE_NOT_AVAILABLE = 0x2013
    DEVICE_BUSY = 0x2019
    INVALID_PARENT_OBJECT = 0x201A
    INVALID_PARAMETER = 0x201D
    SESSION_ALREADY_OPEN = 0x201E
    TRANSACTION_CANCELLED = 0x201F


class EventCode(IntEnum):
    OBJECT_ADDED = 0x4002
    OBJECT_REMOVED = 0x4003
    STORE_ADDED = 0x4004
    STORE_REMOVED = 0x4005
    DEVICE_INFO_CHANGED = 0x4008
    STORAGE_INFO_CHANGED = 0x400C
    CAPTURE_COMPLETE = 0x400D


def _enum_name(enum_cls: type[IntEnum], value: int) -> str:
    try:
        return enum_cls(value).name
    except ValueError:
        return f"0x{value:04X}"


def packet_name(ptype: int) -> str:
    return _enum_name(PacketType, ptype)


def opcode_name(code: int) -> str:
    return _enum_name(OpCode, code)


def response_name(code: int) -> str:
    return _enum_name(ResponseCode, code)


def event_name(code: int) -> str:
    return _enum_name(EventCode, code)


class PtpIpError(Exception):
    """Bazowy błąd komunikacji z aparatem."""


class PtpIpConnectionError(PtpIpError):
    """Błąd warstwy połączenia — sesję trzeba nawiązać od nowa."""


class PtpIpTimeout(PtpIpConnectionError):
    """Aparat nie odpowiedział w wyznaczonym czasie."""


class PtpIpProtocolError(PtpIpConnectionError):
    """Aparat przysłał dane niezgodne z protokołem."""


class PtpIpInitFailed(PtpIpConnectionError):
    def __init__(self, reason: int, stage: str) -> None:
        super().__init__(f"Aparat odrzucił inicjalizację kanału {stage} (kod 0x{reason:X})")
        self.reason = reason
        self.stage = stage


class PtpResponseError(PtpIpError):
    def __init__(self, code: int, opcode: int) -> None:
        super().__init__(f"{opcode_name(opcode)} zakończone kodem {response_name(code)} (0x{code:04X})")
        self.code = code
        self.opcode = opcode


@dataclass(frozen=True)
class PtpResponse:
    code: int
    params: tuple[int, ...]
    data: bytes


def _decode_utf16z(raw: bytes | bytearray) -> str:
    text = bytes(raw).decode("utf-16-le", errors="replace")
    nul = text.find("\x00")
    return text[:nul] if nul >= 0 else text


class PtpIpCamera:
    """Połączenie PTP/IP z aparatem: kanał komend, kanał zdarzeń i sesja PTP."""

    def __init__(
        self,
        host: str,
        port: int = DEFAULT_PORT,
        *,
        guid: bytes,
        client_name: str,
        connect_timeout: float = 5.0,
        io_timeout: float = 20.0,
        handshake_timeout: float = 10.0,
    ) -> None:
        if len(guid) != 16:
            raise ValueError("GUID musi mieć dokładnie 16 bajtów")
        self.host = host
        self.port = int(port)
        self._guid = bytes(guid)
        self._client_name = client_name or "PTP/IP"
        self._connect_timeout = connect_timeout
        self._io_timeout = io_timeout
        self._handshake_timeout = handshake_timeout
        self._cmd: socket.socket | None = None
        self._evt: socket.socket | None = None
        self._tid = 1
        self._session_open = False
        self._pending_events: list[PtpEvent] = []
        self.device_info: DeviceInfo | None = None
        self.connection_number = 0
        self.camera_name = ""
        self.camera_guid = b""
        self.last_activity = time.monotonic()

    # ------------------------------------------------------------------ połączenie

    @property
    def is_connected(self) -> bool:
        return self._cmd is not None and self._evt is not None and self._session_open

    def connect(self) -> None:
        log.info("Łączenie z %s:%d", self.host, self.port)
        try:
            self._cmd = self._open_socket("cmd")
            payload = (
                self._guid
                + self._client_name.encode("utf-16-le")
                + b"\x00\x00"
                + struct.pack("<I", PROTOCOL_VERSION)
            )
            self._send(self._cmd, "cmd", PacketType.INIT_COMMAND_REQUEST, payload)
            ptype, body = self._next_packet(self._cmd, "cmd", self._handshake_timeout, "InitCommandAck")
            if ptype == PacketType.INIT_FAIL:
                reason = struct.unpack_from("<I", body, 0)[0] if len(body) >= 4 else 0
                raise PtpIpInitFailed(reason, "komend")
            if ptype != PacketType.INIT_COMMAND_ACK:
                raise PtpIpProtocolError(f"Oczekiwano InitCommandAck, otrzymano {packet_name(ptype)}")
            if len(body) < 20:
                raise PtpIpProtocolError("InitCommandAck jest za krótki")
            self.connection_number = struct.unpack_from("<I", body, 0)[0]
            self.camera_guid = bytes(body[4:20])
            name_raw = body[20:-4] if len(body) >= 24 else body[20:]
            self.camera_name = _decode_utf16z(name_raw)
            log.info(
                "InitCommandAck: połączenie nr %d, aparat „%s”, GUID %s",
                self.connection_number,
                self.camera_name,
                self.camera_guid.hex(),
            )

            self._evt = self._open_event_socket()
            self._send(
                self._evt, "evt", PacketType.INIT_EVENT_REQUEST, struct.pack("<I", self.connection_number)
            )
            ptype, body = self._next_packet(self._evt, "evt", self._handshake_timeout, "InitEventAck")
            if ptype == PacketType.INIT_FAIL:
                reason = struct.unpack_from("<I", body, 0)[0] if len(body) >= 4 else 0
                raise PtpIpInitFailed(reason, "zdarzeń")
            if ptype != PacketType.INIT_EVENT_ACK:
                raise PtpIpProtocolError(f"Oczekiwano InitEventAck, otrzymano {packet_name(ptype)}")
            log.info("InitEventAck: kanał zdarzeń gotowy")

            # Nikon (np. D5300) nie odpowiada na OpenSession, dopóki nie dostanie ProbeRequest
            # na kanale zdarzeń i GetDeviceInfo przed sesją — tak robi Wireless Mobile Utility.
            self._probe_event_channel()
            self._tid = 1
            resp = self.transaction(OpCode.GET_DEVICE_INFO, timeout=self._handshake_timeout)
            if resp.code == ResponseCode.OK:
                try:
                    self.device_info = parse_device_info(resp.data)
                except PtpParseError as exc:
                    log.warning("Nie można odczytać DeviceInfo przed sesją: %s", exc)
            else:
                log.info("GetDeviceInfo przed sesją zakończone kodem %s", response_name(resp.code))
            self._open_session()
        except BaseException:
            self.close(close_session=False)
            raise
        log.info("Sesja PTP otwarta")

    def _probe_event_channel(self) -> None:
        assert self._evt is not None
        self._send(self._evt, "evt", PacketType.PROBE_REQUEST, b"")
        try:
            ptype, body = self._next_packet(self._evt, "evt", 3.0, "ProbeResponse")
        except PtpIpTimeout:
            log.warning("Brak ProbeResponse na kanale zdarzeń — czekam 1 s i kontynuuję")
            time.sleep(1.0)
            return
        if ptype == PacketType.PROBE_RESPONSE:
            log.info("ProbeResponse: kanał zdarzeń aktywny")
        elif ptype == PacketType.EVENT:
            try:
                self._pending_events.append(parse_event(body))
            except PtpParseError as exc:
                log.warning("Nieprawidłowe zdarzenie: %s", exc)
        else:
            log.warning("Nieoczekiwany pakiet %s zamiast ProbeResponse", packet_name(ptype))

    def _open_session(self) -> None:
        session_ids = [self.connection_number] if self.connection_number else []
        if SESSION_ID not in session_ids:
            session_ids.append(SESSION_ID)
        resp: PtpResponse | None = None
        for session_id in session_ids:
            delay = 0.2
            for _attempt in range(15):
                resp = self.transaction(OpCode.OPEN_SESSION, (session_id,), timeout=self._handshake_timeout)
                if resp.code != ResponseCode.DEVICE_BUSY:
                    break
                time.sleep(delay)
                delay = min(delay * 1.5, 1.5)
            if resp.code == ResponseCode.OK:
                log.info("OpenSession: sesja 0x%08X", session_id)
                self._session_open = True
                return
            if resp.code == ResponseCode.SESSION_ALREADY_OPEN:
                log.warning("Aparat zgłasza, że sesja jest już otwarta — kontynuuję")
                self._session_open = True
                return
            if resp.code == ResponseCode.DEVICE_BUSY:
                break
            log.info("OpenSession z ID 0x%08X odrzucone: %s", session_id, response_name(resp.code))
        assert resp is not None
        raise PtpResponseError(resp.code, OpCode.OPEN_SESSION)

    def close(self, close_session: bool = True) -> None:
        if close_session and self._session_open and self._cmd is not None:
            try:
                self._cmd.settimeout(2.0)
                self.transaction(OpCode.CLOSE_SESSION, timeout=2.0)
                log.info("Sesja PTP zamknięta")
            except PtpIpError as exc:
                log.debug("CloseSession nie powiodło się: %s", exc)
            except OSError as exc:
                log.debug("CloseSession nie powiodło się: %s", exc)
        self._session_open = False
        for sock in (self._cmd, self._evt):
            if sock is None:
                continue
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        self._cmd = None
        self._evt = None

    def abort(self) -> None:
        """Przerywa blokujące operacje na gniazdach. Można wywołać z innego wątku."""
        for sock in (self._cmd, self._evt):
            if sock is None:
                continue
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    # ------------------------------------------------------------------ transakcje

    def transaction(self, opcode: int, params: tuple[int, ...] | list[int] = (), timeout: float | None = None) -> PtpResponse:
        sock = self._cmd
        if sock is None:
            raise PtpIpConnectionError("Brak połączenia z aparatem")
        params = tuple(int(p) & 0xFFFFFFFF for p in params)
        if len(params) > 5:
            raise ValueError("OperationRequest przyjmuje maksymalnie 5 parametrów")

        tid = self._tid
        self._tid = 1 if self._tid >= 0xFFFFFFFE else self._tid + 1
        payload = struct.pack("<IHI", DATA_PHASE_NO_DATA_OR_IN, opcode, tid)
        if params:
            payload += struct.pack(f"<{len(params)}I", *params)

        wait = timeout if timeout is not None else self._io_timeout
        previous_timeout = sock.gettimeout()
        if timeout is not None:
            sock.settimeout(timeout)
        try:
            self._send(sock, "cmd", PacketType.OPERATION_REQUEST, payload)
            data: bytearray | None = None
            expected: int | None = None
            while True:
                ptype, body = self._next_packet(sock, "cmd", wait, f"odpowiedzi na {opcode_name(opcode)}")
                if ptype == PacketType.START_DATA:
                    if len(body) < 12:
                        raise PtpIpProtocolError("Pakiet StartData jest za krótki")
                    rtid, total = struct.unpack_from("<IQ", body, 0)
                    self._check_tid(tid, rtid, "StartData")
                    expected = total
                    data = bytearray()
                elif ptype in (PacketType.DATA, PacketType.END_DATA):
                    if data is None:
                        raise PtpIpProtocolError(f"{packet_name(ptype)} bez wcześniejszego StartData")
                    if len(body) < 4:
                        raise PtpIpProtocolError(f"Pakiet {packet_name(ptype)} jest za krótki")
                    rtid = struct.unpack_from("<I", body, 0)[0]
                    self._check_tid(tid, rtid, packet_name(ptype))
                    data += memoryview(body)[4:]
                elif ptype == PacketType.OPERATION_RESPONSE:
                    if len(body) < 6:
                        raise PtpIpProtocolError("OperationResponse jest za krótki")
                    code, rtid = struct.unpack_from("<HI", body, 0)
                    self._check_tid(tid, rtid, "OperationResponse")
                    count = min((len(body) - 6) // 4, 5)
                    rparams = struct.unpack_from(f"<{count}I", body, 6) if count else ()
                    if expected is not None and data is not None and len(data) != expected:
                        log.warning(
                            "%s: zapowiedziano %d B danych, odebrano %d B",
                            opcode_name(opcode),
                            expected,
                            len(data),
                        )
                    self.last_activity = time.monotonic()
                    return PtpResponse(code=code, params=tuple(rparams), data=bytes(data) if data else b"")
                elif ptype == PacketType.EVENT:
                    try:
                        self._pending_events.append(parse_event(body))
                    except PtpParseError as exc:
                        log.warning("Nieprawidłowe zdarzenie na kanale komend: %s", exc)
                elif ptype == PacketType.CANCEL:
                    raise PtpIpProtocolError(f"Aparat anulował transakcję {opcode_name(opcode)}")
                else:
                    log.warning("Nieoczekiwany pakiet %s podczas %s", packet_name(ptype), opcode_name(opcode))
        finally:
            if timeout is not None and self._cmd is sock:
                try:
                    sock.settimeout(previous_timeout)
                except OSError:
                    pass

    def request(
        self,
        opcode: int,
        params: tuple[int, ...] | list[int] = (),
        timeout: float | None = None,
        busy_retries: int = 30,
    ) -> PtpResponse:
        """Wykonuje operację, ponawiając ją przy DeviceBusy. Zwraca tylko odpowiedź OK."""
        delay = 0.1
        for _attempt in range(busy_retries + 1):
            resp = self.transaction(opcode, params, timeout)
            if resp.code == ResponseCode.OK:
                return resp
            if resp.code == ResponseCode.DEVICE_BUSY:
                log.debug("%s: aparat zajęty, ponawiam za %.2f s", opcode_name(opcode), delay)
                time.sleep(delay)
                delay = min(delay * 1.6, 1.0)
                continue
            if resp.code == ResponseCode.SESSION_NOT_OPEN:
                self._session_open = False
                raise PtpIpConnectionError("Aparat zamknął sesję PTP")
            raise PtpResponseError(resp.code, opcode)
        raise PtpResponseError(ResponseCode.DEVICE_BUSY, opcode)

    # ------------------------------------------------------------------ operacje PTP

    def get_device_info(self) -> DeviceInfo:
        resp = self.request(OpCode.GET_DEVICE_INFO)
        info = parse_device_info(resp.data)
        log.info(
            "Aparat: %s %s, wersja %s, nr seryjny %s",
            info.manufacturer,
            info.model,
            info.device_version,
            info.serial_number,
        )
        return info

    def get_storage_ids(self) -> list[int]:
        resp = self.request(OpCode.GET_STORAGE_IDS)
        return parse_u32_array(resp.data)

    def get_object_handles(self, storage_id: int = ALL_STORAGES, object_format: int = 0, parent: int = 0) -> list[int]:
        resp = self.request(
            OpCode.GET_OBJECT_HANDLES,
            (storage_id, object_format, parent),
            timeout=max(self._io_timeout, 90.0),
        )
        return parse_u32_array(resp.data)

    def get_object_info(self, handle: int) -> ObjectInfo:
        resp = self.request(OpCode.GET_OBJECT_INFO, (handle,))
        return parse_object_info(handle, resp.data)

    def get_thumb(self, handle: int) -> bytes:
        resp = self.request(OpCode.GET_THUMB, (handle,), timeout=max(self._io_timeout, 30.0))
        return resp.data

    def get_partial_object(self, handle: int, offset: int, max_bytes: int) -> bytes:
        resp = self.request(
            OpCode.GET_PARTIAL_OBJECT,
            (handle, offset, max_bytes),
            timeout=max(self._io_timeout, 60.0),
        )
        data = resp.data
        if resp.params and resp.params[0] < len(data):
            data = data[: resp.params[0]]
        return data

    # ------------------------------------------------------------------ zdarzenia

    def poll_events(self) -> list[PtpEvent]:
        """Nieblokująco odbiera zdarzenia i odpowiada na ProbeRequest (poza transakcją)."""
        sockets = [s for s in (self._cmd, self._evt) if s is not None]
        if not sockets:
            raise PtpIpConnectionError("Brak połączenia z aparatem")
        for _round in range(64):
            try:
                readable, _, errored = select.select(sockets, [], sockets, 0)
            except (OSError, ValueError) as exc:
                raise PtpIpConnectionError(f"Błąd gniazda: {exc}") from exc
            if errored:
                raise PtpIpConnectionError("Błąd gniazda połączenia z aparatem")
            if not readable:
                break
            for sock in readable:
                self._service_channel(sock)
        events = self._pending_events
        self._pending_events = []
        return events

    def _service_channel(self, sock: socket.socket) -> None:
        """Odbiera jeden pakiet spoza bieżącej operacji: odpowiada na ProbeRequest, kolejkuje zdarzenia."""
        channel = "evt" if sock is self._evt else "cmd"
        ptype, body = self._recv(sock, channel)
        if ptype == PacketType.PROBE_REQUEST:
            self._send(sock, channel, PacketType.PROBE_RESPONSE, b"")
        elif ptype == PacketType.EVENT:
            try:
                self._pending_events.append(parse_event(body))
            except PtpParseError as exc:
                log.warning("Nieprawidłowe zdarzenie: %s", exc)
        elif ptype == PacketType.PROBE_RESPONSE:
            pass
        else:
            log.warning("Nieoczekiwany pakiet %s na kanale %s", packet_name(ptype), channel)

    # ------------------------------------------------------------------ niskopoziomowe

    def _next_packet(self, sock: socket.socket, channel: str, timeout: float, what: str) -> tuple[int, bytearray]:
        """Czeka na pakiet z gniazda `sock`, obsługując w tym czasie drugi kanał.

        Aparat może w dowolnej chwili wysłać ProbeRequest lub zdarzenie na drugim kanale
        i wstrzymać pracę do czasu odpowiedzi — dlatego nie wolno blokować się na jednym gnieździe.
        """
        deadline = time.monotonic() + timeout
        while True:
            watched = [s for s in (self._cmd, self._evt) if s is not None]
            if sock not in watched:
                raise PtpIpConnectionError("Brak połączenia z aparatem")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise PtpIpTimeout(f"Aparat nie odpowiada — brak {what} w ciągu {timeout:.0f} s (kanał {channel})")
            try:
                readable, _, errored = select.select(watched, [], watched, min(remaining, 0.5))
            except (OSError, ValueError) as exc:
                raise PtpIpConnectionError(f"Błąd gniazda: {exc}") from exc
            if errored:
                raise PtpIpConnectionError("Błąd gniazda połączenia z aparatem")
            for other in readable:
                if other is not sock:
                    self._service_channel(other)
            if sock not in readable:
                continue
            ptype, body = self._recv(sock, channel)
            if ptype == PacketType.PROBE_REQUEST:
                self._send(sock, channel, PacketType.PROBE_RESPONSE, b"")
                continue
            return ptype, body

    def _open_event_socket(self) -> socket.socket:
        for attempt in range(3):
            try:
                return self._open_socket("evt")
            except PtpIpConnectionError as exc:
                if attempt == 2 or not isinstance(exc.__cause__, ConnectionRefusedError):
                    raise
                log.info("Kanał zdarzeń jeszcze niedostępny — ponawiam")
                time.sleep(0.5)
        raise AssertionError("unreachable")

    def _open_socket(self, channel: str) -> socket.socket:
        try:
            sock = socket.create_connection((self.host, self.port), timeout=self._connect_timeout)
        except OSError as exc:
            raise PtpIpConnectionError(
                f"Nie można połączyć się z {self.host}:{self.port} (kanał {channel}): {exc}"
            ) from exc
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        except OSError:
            pass
        sock.settimeout(self._io_timeout)
        try:
            log.debug("Kanał %s połączony: %s -> %s", channel, sock.getsockname(), sock.getpeername())
        except OSError:
            pass
        return sock

    def _check_tid(self, expected: int, received: int, what: str) -> None:
        if expected != received:
            log.warning("%s: transaction id %d zamiast oczekiwanego %d", what, received, expected)

    def _send(self, sock: socket.socket, channel: str, ptype: int, payload: bytes) -> None:
        length = _HEADER.size + len(payload)
        packet = _HEADER.pack(length, ptype) + payload
        if packet_log.isEnabledFor(logging.DEBUG):
            self._log_packet("TX", channel, ptype, length, payload)
        try:
            sock.sendall(packet)
        except socket.timeout as exc:
            raise PtpIpTimeout(f"Przekroczono czas wysyłania do aparatu ({channel})") from exc
        except OSError as exc:
            raise PtpIpConnectionError(f"Błąd wysyłania do aparatu: {exc}") from exc

    def _recv(self, sock: socket.socket, channel: str) -> tuple[int, bytearray]:
        header = self._recv_exact(sock, _HEADER.size)
        length, ptype = _HEADER.unpack(header)
        if length < _HEADER.size or length > MAX_PACKET_SIZE:
            raise PtpIpProtocolError(f"Nieprawidłowa długość pakietu: {length}")
        body = self._recv_exact(sock, length - _HEADER.size) if length > _HEADER.size else bytearray()
        if packet_log.isEnabledFor(logging.DEBUG):
            self._log_packet("RX", channel, ptype, length, body)
        return ptype, body

    def _recv_exact(self, sock: socket.socket, size: int) -> bytearray:
        buffer = bytearray(size)
        view = memoryview(buffer)
        received = 0
        while received < size:
            try:
                count = sock.recv_into(view[received:], size - received)
            except socket.timeout as exc:
                raise PtpIpTimeout("Aparat nie odpowiada (przekroczono czas oczekiwania)") from exc
            except OSError as exc:
                raise PtpIpConnectionError(f"Błąd odbioru danych z aparatu: {exc}") from exc
            if count == 0:
                raise PtpIpConnectionError("Aparat zamknął połączenie")
            received += count
        return buffer

    @staticmethod
    def _log_packet(direction: str, channel: str, ptype: int, length: int, body: bytes | bytearray) -> None:
        header_hex = _HEADER.pack(length, ptype).hex(" ")
        preview = bytes(body[:48]).hex(" ")
        more = f" … (+{len(body) - 48} B)" if len(body) > 48 else ""
        packet_log.debug(
            "%s [%s] %-20s len=%-8d hdr=[%s] dane=[%s]%s",
            direction,
            channel,
            packet_name(ptype),
            length,
            header_hex,
            preview,
            more,
        )
