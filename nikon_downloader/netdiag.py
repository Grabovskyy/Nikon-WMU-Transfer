"""Diagnostyka sieci i zrozumiałe komunikaty o błędach połączenia."""

from __future__ import annotations

import errno
import socket

from .ptpip import (
    PtpIpConnectionError,
    PtpIpInitFailed,
    PtpIpProtocolError,
    PtpIpTimeout,
    PtpResponseError,
)

_WSA_CONN_REFUSED = 10061
_WSA_TIMED_OUT = 10060
_WSA_NET_UNREACH = 10051
_WSA_HOST_UNREACH = 10065
_WSA_CONN_RESET = 10054
_WSA_CONN_ABORTED = 10053
_WSA_NET_DOWN = 10050
_WSA_ADDR_NOT_AVAIL = 10049


def local_ipv4_addresses() -> list[str]:
    addresses: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addresses.add(info[4][0])
    except OSError:
        pass
    addresses.discard("127.0.0.1")
    return sorted(addresses)


def route_source_address(host: str) -> str | None:
    """Adres lokalnej karty, przez którą system wyśle pakiety do hosta (bez wysyłania danych)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect((host, 9))
        return sock.getsockname()[0]
    except OSError:
        return None
    finally:
        sock.close()


def same_subnet_addresses(host: str) -> list[str]:
    prefix = host.rsplit(".", 1)[0] + "."
    return [ip for ip in local_ipv4_addresses() if ip.startswith(prefix)]


def _router_conflict_text(host: str) -> str:
    return (
        f"Aparat Nikon zawsze używa adresu {host}. Ten sam adres ma większość domowych routerów. "
        "Jeśli komputer jest jednocześnie podłączony do routera (np. kablem Ethernet albo drugą kartą Wi-Fi), "
        "połączenie trafia do routera zamiast do aparatu.\n\n"
        "Rozwiązanie: odłącz kabel sieciowy lub wyłącz drugą kartę sieciową na czas pobierania "
        "i upewnij się, że komputer jest połączony z siecią Wi-Fi aparatu (Nikon_WU2_…)."
    )


def describe_connection_error(exc: BaseException, host: str, port: int) -> tuple[str, str]:
    """Zwraca (tytuł, opis) błędu połączenia w zrozumiałej formie."""
    cause: BaseException = exc.__cause__ or exc
    winerror = getattr(cause, "winerror", None)
    err_no = getattr(cause, "errno", None)
    in_subnet = same_subnet_addresses(host)
    subnet = host.rsplit(".", 1)[0] + ".x"

    hints: list[str] = []
    if len(in_subnet) > 1:
        hints.append(
            f"Uwaga: komputer ma kilka adresów w sieci {subnet} ({', '.join(in_subnet)}). "
            "To typowy objaw konfliktu z routerem. " + _router_conflict_text(host)
        )

    if isinstance(exc, PtpIpInitFailed):
        title = "Aparat odrzucił połączenie"
        message = (
            f"Aparat odmówił nawiązania połączenia (kod 0x{exc.reason:X}). Najczęściej oznacza to, że aparat jest "
            "połączony z innym urządzeniem (np. telefonem z aplikacją Wireless Mobile Utility) albo nie zakończył "
            "poprzedniej sesji.\n\nWyłącz i ponownie włącz Wi-Fi w aparacie, rozłącz inne urządzenia i spróbuj ponownie."
        )
    elif isinstance(cause, ConnectionRefusedError) or winerror == _WSA_CONN_REFUSED or err_no == errno.ECONNREFUSED:
        title = "Połączenie odrzucone"
        message = f"Urządzenie pod adresem {host} odrzuciło połączenie na porcie {port}. "
        if host == "192.168.1.1":
            message += "To najprawdopodobniej router, a nie aparat.\n\n" + _router_conflict_text(host)
        else:
            message += "Sprawdź, czy adres aparatu w ustawieniach jest poprawny."
    elif (
        isinstance(exc, PtpIpTimeout)
        or isinstance(cause, (socket.timeout, TimeoutError))
        or winerror == _WSA_TIMED_OUT
        or err_no == errno.ETIMEDOUT
    ):
        title = "Aparat nie odpowiada"
        message = f"Brak odpowiedzi od {host}:{port}. "
        if not in_subnet:
            message += (
                f"Komputer nie ma adresu w sieci {subnet} — najpewniej nie jest połączony z siecią Wi-Fi aparatu. "
                "Połącz się z siecią Nikon_WU2_… i poczekaj kilka sekund."
            )
        else:
            message += (
                "Sprawdź, czy Wi-Fi w aparacie jest nadal włączone i czy aparat nie przeszedł w stan uśpienia "
                "(wydłuż czas autowyłączania)."
            )
    elif winerror in (_WSA_NET_UNREACH, _WSA_HOST_UNREACH, _WSA_NET_DOWN, _WSA_ADDR_NOT_AVAIL) or err_no in (
        errno.ENETUNREACH,
        errno.EHOSTUNREACH,
    ):
        title = "Sieć aparatu jest niedostępna"
        message = (
            f"Komputer nie ma trasy do adresu {host}. Połącz się z siecią Wi-Fi aparatu (Nikon_WU2_…) "
            "i upewnij się, że Wi-Fi w aparacie jest włączone."
        )
    elif (
        isinstance(cause, (ConnectionResetError, ConnectionAbortedError))
        or winerror in (_WSA_CONN_RESET, _WSA_CONN_ABORTED)
    ):
        title = "Połączenie zostało zerwane"
        message = (
            "Aparat przerwał połączenie. Mogło dojść do wyłączenia Wi-Fi w aparacie, uśpienia aparatu "
            "lub słabego sygnału. Aplikacja spróbuje połączyć się ponownie."
        )
    elif isinstance(exc, PtpIpProtocolError):
        title = "Nieoczekiwana odpowiedź"
        message = (
            f"Urządzenie pod adresem {host}:{port} odpowiedziało w sposób niezgodny z protokołem PTP/IP ({exc}). "
            "Upewnij się, że łączysz się z aparatem, a nie z innym urządzeniem."
        )
        if host == "192.168.1.1":
            message += "\n\n" + _router_conflict_text(host)
    elif isinstance(exc, PtpResponseError):
        title = "Aparat zgłosił błąd"
        message = f"Operacja nie powiodła się: {exc}. Spróbuj wyłączyć i włączyć Wi-Fi w aparacie."
    elif isinstance(exc, PtpIpConnectionError):
        title = "Problem z połączeniem"
        message = f"{exc}. Aplikacja spróbuje połączyć się ponownie."
    else:
        title = "Błąd połączenia"
        message = str(exc) or exc.__class__.__name__

    if hints:
        message += "\n\n" + "\n\n".join(hints)
    return title, message


def diagnostics_summary(host: str, port: int) -> str:
    lines = [f"Adres aparatu: {host}:{port}"]
    addresses = local_ipv4_addresses()
    lines.append(f"Adresy IPv4 komputera: {', '.join(addresses) if addresses else 'brak'}")
    route = route_source_address(host)
    lines.append(f"Trasa do aparatu przez interfejs: {route or 'brak trasy'}")
    in_subnet = same_subnet_addresses(host)
    if len(in_subnet) > 1:
        lines.append(f"OSTRZEŻENIE: kilka adresów w tej samej podsieci ({', '.join(in_subnet)}) — możliwy konflikt z routerem.")
    elif not in_subnet:
        lines.append("Komputer nie ma adresu w podsieci aparatu — prawdopodobnie brak połączenia z Wi-Fi aparatu.")
    return "\n".join(lines)
