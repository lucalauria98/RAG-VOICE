"""Telefon-Steuerung im RAG-Server (Port 8000): Anruf auslösen und beenden, Zustand für die Oberfläche.

Der Anruf selbst läuft über den Telefon-Port des Voice-Dienstes (`voice/telefon.py`, nur dieser geht durch den Tunnel).
Angerufen wird ausschließlich die Zielnummer aus den Einstellungen, nie eine Nummer aus der Anfrage.
"""
import httpx
from fastapi import APIRouter, Depends, HTTPException

from voice import telefon_kern as kern
from voice_steuerung import nur_lokal, veroeffentlichen

router = APIRouter(prefix="/api/voice")


async def _port_bereit(port: int) -> bool:
    try:
        async with httpx.AsyncClient() as c:
            return (await c.get(f"http://127.0.0.1:{port}/status", timeout=1.5)).status_code == 200
    except httpx.HTTPError:
        return False


@router.get("/telefon")
async def telefon_status() -> dict:
    t = kern.konfig()
    fehlt = kern.luecken(t)
    z = kern.zustand_lesen()
    port_ok = await _port_bereit(int(t["port"])) if t["aktiv"] else False
    if not fehlt and not port_ok:
        fehlt.append("Sprachdienst läuft nicht (Telefon-Port nicht erreichbar) – Dienst starten bzw. neu starten")
    return {"aktiv": t["aktiv"], "bereit": not fehlt, "fehlt": fehlt, "laeuft": z.get("zustand") in kern.LAUFEND,
            "anruf": kern.oeffentlich(z), "ziel_ende": t["ziel_nummer"][-4:] if t["ziel_nummer"] else ""}


@router.post("/anruf", dependencies=[Depends(nur_lokal)])
async def anrufen() -> dict:
    t = kern.konfig()
    if fehlt := kern.luecken(t):
        raise HTTPException(400, "; ".join(fehlt) + ".")
    if not await _port_bereit(int(t["port"])):
        raise HTTPException(503, "Telefon-Port nicht erreichbar – Sprachdienst starten bzw. neu starten.")
    try:
        z = kern.neuer_anruf(int(t["max_minuten"]))
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    veroeffentlichen(z["sitzung"], {"typ": "anruf", "zustand": "waehlt"})
    try:
        z["call_sid"] = await kern.anruf_starten(t, z)
    except RuntimeError as exc:
        kern.beenden("fehlgeschlagen")
        veroeffentlichen(z["sitzung"], {"typ": "getrennt", "grund": "fehlgeschlagen", "meldung": str(exc)})
        raise HTTPException(502, str(exc)) from exc
    kern.zustand_schreiben({**kern.zustand_lesen(), "call_sid": z["call_sid"]})
    return {"sitzung": z["sitzung"], "anruf": kern.oeffentlich(kern.zustand_lesen())}


@router.post("/auflegen", dependencies=[Depends(nur_lokal)])
async def auflegen() -> dict:
    z = kern.zustand_lesen()
    if z.get("zustand") not in kern.LAUFEND:
        return {"anruf": kern.oeffentlich(z)}
    await kern.anruf_beenden(kern.konfig(), z.get("call_sid", ""))
    kern.beenden("aufgelegt")
    veroeffentlichen(z["sitzung"], {"typ": "getrennt", "grund": "aufgelegt"})
    return {"anruf": kern.oeffentlich(kern.zustand_lesen())}
