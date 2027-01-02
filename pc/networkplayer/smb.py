"""윈도우 공유 폴더 연결.

윈도우는 \\\\PC이름\\공유 경로를 파일 탐색기처럼 그대로 열 수 있어서, 휴대폰 앱처럼 SMB를
직접 구현할 필요가 없다. 여기서는 아이디/비밀번호로 로그인(WNetAddConnection2)과
PC의 공유 폴더 목록(NetShareEnum)만 맡는다.
"""
from __future__ import annotations

import sys


class SmbError(Exception):
    pass


def unc_server(path: str) -> str | None:
    """'\\\\PC\\공유\\폴더' → 'PC'"""
    p = path.replace("/", "\\")
    if not p.startswith("\\\\"):
        return None
    parts = [x for x in p[2:].split("\\") if x]
    return parts[0] if parts else None


def unc_share_root(path: str) -> str | None:
    """'\\\\PC\\공유\\폴더' → '\\\\PC\\공유'"""
    p = path.replace("/", "\\")
    if not p.startswith("\\\\"):
        return None
    parts = [x for x in p[2:].split("\\") if x]
    if len(parts) < 2:
        return None
    return "\\\\" + parts[0] + "\\" + parts[1]


def normalize_unc(text: str) -> str:
    """'PC/공유', 'smb://PC/공유', '\\\\PC\\공유\\' 모두 '\\\\PC\\공유' 로."""
    t = text.strip().strip('"')
    if t.lower().startswith("smb://"):
        t = t[6:]
    t = t.replace("/", "\\").strip("\\")
    return "\\\\" + t if t else ""


_ERRORS = {
    5: "접근이 거부됐어요. 아이디/비밀번호나 공유 권한을 확인해 주세요.",
    53: "PC를 찾을 수 없어요. PC 이름이나 IP 주소를 확인해 주세요.",
    67: "공유 이름을 찾을 수 없어요.",
    86: "비밀번호가 틀렸어요.",
    1219: "같은 PC에 다른 계정으로 이미 연결돼 있어요. 기존 연결을 끊고 다시 시도해 주세요.",
    1326: "아이디 또는 비밀번호가 틀렸어요.",
    1311: "로그인 서버를 찾을 수 없어요.",
    1909: "계정이 잠겼어요. 잠시 뒤에 다시 시도해 주세요.",
    2202: "아이디 형식이 올바르지 않아요.",
}


def error_message(code: int) -> str:
    return _ERRORS.get(code, f"연결하지 못했어요 (오류 코드 {code}).")


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _NETRESOURCE(ctypes.Structure):
        _fields_ = [
            ("dwScope", wintypes.DWORD),
            ("dwType", wintypes.DWORD),
            ("dwDisplayType", wintypes.DWORD),
            ("dwUsage", wintypes.DWORD),
            ("lpLocalName", wintypes.LPWSTR),
            ("lpRemoteName", wintypes.LPWSTR),
            ("lpComment", wintypes.LPWSTR),
            ("lpProvider", wintypes.LPWSTR),
        ]

    class _SHARE_INFO_1(ctypes.Structure):
        _fields_ = [
            ("shi1_netname", wintypes.LPWSTR),
            ("shi1_type", wintypes.DWORD),
            ("shi1_remark", wintypes.LPWSTR),
        ]

    _mpr = ctypes.WinDLL("mpr")
    _netapi = ctypes.WinDLL("netapi32")
    _mpr.WNetAddConnection2W.argtypes = [ctypes.POINTER(_NETRESOURCE), wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    _mpr.WNetAddConnection2W.restype = wintypes.DWORD
    _mpr.WNetCancelConnection2W.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.BOOL]
    _mpr.WNetCancelConnection2W.restype = wintypes.DWORD

    class _FILETIME(ctypes.Structure):
        _fields_ = [("lo", wintypes.DWORD), ("hi", wintypes.DWORD)]

    class _CREDENTIAL(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", _FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        ]

    _advapi = ctypes.WinDLL("advapi32")
    _advapi.CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIAL), wintypes.DWORD]
    _advapi.CredWriteW.restype = wintypes.BOOL

    def save_credential(server: str, user: str, password: str) -> bool:
        """윈도우 자격 증명 관리자에 저장 (cmdkey /add 와 같음). 재부팅 뒤에도 공유 폴더가 바로 열린다."""
        blob = password.encode("utf-16-le")
        buf = (ctypes.c_ubyte * max(1, len(blob))).from_buffer_copy(blob or b"\0")
        cred = _CREDENTIAL()
        cred.Type = 2          # CRED_TYPE_DOMAIN_PASSWORD
        cred.TargetName = server
        cred.CredentialBlobSize = len(blob)
        cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
        cred.Persist = 3       # CRED_PERSIST_ENTERPRISE
        cred.UserName = user
        return bool(_advapi.CredWriteW(ctypes.byref(cred), 0))

    RESOURCETYPE_DISK = 1
    CONNECT_TEMPORARY = 4

    def connect(unc: str, user: str = "", password: str = "") -> None:
        """공유 폴더에 로그인. 이미 연결돼 있으면 그대로 둔다."""
        root = unc_share_root(unc) or unc
        nr = _NETRESOURCE()
        nr.dwType = RESOURCETYPE_DISK
        nr.lpRemoteName = root
        code = _mpr.WNetAddConnection2W(ctypes.byref(nr), password or None, user or None, CONNECT_TEMPORARY)
        if code == 1219:
            # 같은 PC에 다른 계정으로 붙어 있던 연결을 끊고 한 번만 다시 시도
            _mpr.WNetCancelConnection2W(root, 0, True)
            code = _mpr.WNetAddConnection2W(ctypes.byref(nr), password or None, user or None, CONNECT_TEMPORARY)
        if code not in (0, 85):  # 85 = 이미 연결됨
            raise SmbError(error_message(code))
        if user:
            server = unc_server(root)
            if server:
                save_credential(server, user, password)

    def disconnect(unc: str) -> None:
        root = unc_share_root(unc) or unc
        _mpr.WNetCancelConnection2W(root, 0, True)

    def list_shares(server: str) -> list[str]:
        """PC의 공유 폴더 이름들 (숨김 공유 C$ 같은 건 뺀다)."""
        buf = ctypes.c_void_p()
        read = wintypes.DWORD()
        total = wintypes.DWORD()
        resume = wintypes.DWORD()
        code = _netapi.NetShareEnum(
            ctypes.c_wchar_p("\\\\" + server.strip("\\")), 1, ctypes.byref(buf), 0xFFFFFFFF,
            ctypes.byref(read), ctypes.byref(total), ctypes.byref(resume),
        )
        if code not in (0, 234):
            raise SmbError(error_message(code))
        try:
            arr = ctypes.cast(buf, ctypes.POINTER(_SHARE_INFO_1 * read.value)).contents
            names = []
            for info in arr:
                stype = info.shi1_type & 0xFF
                name = info.shi1_netname or ""
                if stype == 0 and not name.endswith("$"):  # 0 = 디스크 공유
                    names.append(name)
            return sorted(names, key=str.lower)
        finally:
            _netapi.NetApiBufferFree(buf)

else:  # 개발용 (리눅스에서 시험할 때)
    def save_credential(server: str, user: str, password: str) -> bool:
        return False

    def connect(unc: str, user: str = "", password: str = "") -> None:
        return None

    def disconnect(unc: str) -> None:
        return None

    def list_shares(server: str) -> list[str]:
        raise SmbError("윈도우에서만 공유 폴더 목록을 볼 수 있어요.")
