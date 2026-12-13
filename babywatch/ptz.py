"""Read the camera's (Tapo C230) current position and presets to tell whether it faces the cot or the changing table.

Adults sometimes turn the lens to the changing table by hand in the Tapo app; babywatch needs to know so it doesn't
judge the changing table as if it were the cot, and can still detect nappy changes. Uses ONVIF GetStatus / GetPresets
(the same interface Frigate uses to control PTZ), sending just two kinds of SOAP request with no extra libraries.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
from datetime import datetime, timezone

import requests

WSSE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
WSU = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"
PT_TYPE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest"
NONCE_TYPE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary"


class Ptz:
    def __init__(self, host: str, port: int, user: str, password: str, profile: str = "profile_1",
                 tolerance: float = 0.05):
        self.url = f"http://{host}:{port}/onvif/service"
        self.user, self.password, self.profile = user, password, profile
        self.tolerance = tolerance       # max distance from a preset's coordinates to count as "at that preset"
        self.presets: dict[str, tuple[float, float]] = {}

    def _call(self, body: str) -> str:
        nonce = os.urandom(16)
        created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        digest = base64.b64encode(hashlib.sha1(nonce + created.encode() + self.password.encode()).digest()).decode()
        envelope = f"""<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Header>
<Security s:mustUnderstand="1" xmlns="{WSSE}"><UsernameToken><Username>{self.user}</Username>
<Password Type="{PT_TYPE}">{digest}</Password><Nonce EncodingType="{NONCE_TYPE}">{base64.b64encode(nonce).decode()}</Nonce>
<Created xmlns="{WSU}">{created}</Created></UsernameToken></Security></s:Header>
<s:Body xmlns:tptz="http://www.onvif.org/ver20/ptz/wsdl">{body}</s:Body></s:Envelope>"""
        resp = requests.post(self.url, data=envelope.encode(), timeout=5,
                             headers={"Content-Type": "application/soap+xml; charset=utf-8"})
        resp.raise_for_status()
        return resp.text

    @staticmethod
    def _pan_tilt(xml: str) -> list[tuple[float, float]]:
        return [(float(x), float(y)) for x, y in
                re.findall(r'PanTilt[^>]*?x="([-\d.eE]+)"[^>]*?y="([-\d.eE]+)"', xml)]

    def load_presets(self) -> dict[str, tuple[float, float]]:
        xml = self._call(f"<tptz:GetPresets><tptz:ProfileToken>{self.profile}</tptz:ProfileToken></tptz:GetPresets>")
        presets = {}
        for block in re.findall(r"<[^>]*?Preset [^>]*>.*?</[^>]*?Preset>", xml, re.S):
            name = re.search(r"<[^>]*?Name>([^<]*)<", block)
            pos = self._pan_tilt(block)
            if name and pos:
                presets[name.group(1)] = pos[0]
        self.presets = presets
        return presets

    def position(self) -> tuple[float, float]:
        xml = self._call(f"<tptz:GetStatus><tptz:ProfileToken>{self.profile}</tptz:ProfileToken></tptz:GetStatus>")
        pos = self._pan_tilt(xml)
        if not pos:
            raise ValueError("GetStatus 没有返回坐标")
        return pos[0]

    def where(self, pos: tuple[float, float] | None = None) -> str | None:
        """The nearest preset (within tolerance); None if none is close (moving, or manually pointed elsewhere)."""
        pos = pos or self.position()
        best, dist = None, 1e9
        for name, (x, y) in self.presets.items():
            d = max(abs(pos[0] - x), abs(pos[1] - y))
            if d < dist:
                best, dist = name, d
        return best if dist <= self.tolerance else None
