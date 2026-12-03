"""
Actualizador automático de ELO de Valorant para GitHub Actions (sin PC encendido).

Funcionamiento:
  1. Comprueba si Leviathan está en directo en Twitch o Kick.
     (Si se ejecuta manualmente desde GitHub con workflow_dispatch, fuerza la prueba
      aunque esté offline).
  2. Si está en directo, consulta su rango/RR actual en HenrikDev Valorant API.
  3. Busca el embed existente de tu bot en #🏆・elo-valorant y lo edita en el sitio.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

CHANNEL_NAME = "🏆・elo-valorant"
TWITCH_CHANNEL = "leviathan"
KICK_CHANNEL = "leviathan"
COLOR_RED = 0xFF4655


def http_get_text(url: str, headers: dict | None = None, timeout: int = 15) -> tuple[int, str]:
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode("utf-8", errors="replace")


def discord_api(method: str, path: str, bot_token: str, payload: dict | None = None):
    url = f"https://discord.com/api/v10{path}"
    headers = {
        "Authorization": f"Bot {bot_token}",
        "User-Agent": "DiscordBot (https://discord.com, 1.0)",
        "Content-Type": "application/json",
    }
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Discord API {method} {path} -> HTTP {err.code}: {raw}") from err


def is_twitch_live(channel: str) -> bool:
    url = f"https://www.twitch.tv/{channel.lower()}"
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
        )
    }
    try:
        status, html = http_get_text(url, headers=headers)
        if status == 200 and "isLiveBroadcast" in html:
            return True
    except Exception as exc:
        print(f"[Twitch] Error comprobando directo: {exc}")
    return False


def is_kick_live(channel: str) -> bool:
    url = f"https://kick.com/api/v1/channels/{channel.lower()}"
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json",
    }
    try:
        status, body = http_get_text(url, headers=headers)
        if status == 200:
            data = json.loads(body)
            return data.get("livestream") is not None
        print(f"[Kick] Respuesta HTTP {status} al comprobar directo.")
    except Exception as exc:
        print(f"[Kick] Error comprobando directo: {exc}")
    return False


def fetch_valorant_mmr(api_key: str, region: str, platform: str, name: str, tag: str) -> dict:
    url = (
        "https://api.henrikdev.xyz/valorant/v3/mmr/"
        f"{urllib.parse.quote(region)}/{urllib.parse.quote(platform)}/"
        f"{urllib.parse.quote(name)}/{urllib.parse.quote(tag)}"
    )
    status, body = http_get_text(url, headers={"Authorization": api_key})
    parsed = json.loads(body) if body else {}
    if status != 200:
        raise RuntimeError(f"HenrikDev HTTP {status}: {parsed}")
    return parsed.get("data", {})


def build_embed(data: dict, name: str, tag: str) -> dict:
    current = data.get("current") or {}
    tier_name = (current.get("tier") or {}).get("name") or "Sin clasificar"
    rr = current.get("rr")
    last_change = current.get("last_change")
    placement = current.get("leaderboard_placement")
    peak_name = ((data.get("peak") or {}).get("tier") or {}).get("name")

    rr_text = f"**{rr} RR**" if rr is not None else "`--`"
    if last_change is not None:
        sign = "+" if last_change > 0 else ""
        rr_text += f" (`{sign}{last_change}` última)"

    now_ts = int(time.time())
    fields = [
        {"name": "🎖️ Rango actual", "value": f"**{tier_name}**", "inline": True},
        {"name": "📈 RR / Cambio", "value": rr_text, "inline": True},
    ]
    if placement:
        fields.append({"name": "🌐 Top", "value": f"**#{placement}**", "inline": True})
    elif peak_name:
        fields.append({"name": "🏔️ Peak", "value": f"**{peak_name}**", "inline": True})

    return {
        "title": "🏆 ELO en Directo — Valorant (Leviathan)",
        "description": (
            f"Cuenta: `{name}#{tag}`\n"
            f"Última actualización: <t:{now_ts}:t> (<t:{now_ts}:R>)"
        ),
        "color": COLOR_RED,
        "fields": fields,
        "footer": {"text": "Actualización automática cada 20 minutos"},
    }


def find_elo_channel_id(bot_token: str, guild_id: str) -> str:
    _, channels = discord_api("GET", f"/guilds/{guild_id}/channels", bot_token)
    for ch in channels:
        if ch.get("type") == 0 and ch.get("name") == CHANNEL_NAME:
            return ch["id"]
    raise RuntimeError(f"No se encontró el canal #{CHANNEL_NAME} en el servidor {guild_id}.")


def find_bot_embed_message_id(bot_token: str, channel_id: str) -> str | None:
    _, me = discord_api("GET", "/users/@me", bot_token)
    bot_id = me["id"]
    _, messages = discord_api("GET", f"/channels/{channel_id}/messages?limit=25", bot_token)
    for msg in messages:
        if (msg.get("author") or {}).get("id") == bot_id and msg.get("embeds"):
            return msg["id"]
    return None


def main() -> None:
    bot_token = os.environ["DISCORD_BOT_TOKEN"].strip()
    guild_id = os.environ["DISCORD_GUILD_ID"].strip()
    api_key = os.environ["HENRIK_API_KEY"].strip()
    riot_name = os.environ["RIOT_NAME"].strip()
    riot_tag = os.environ["RIOT_TAG"].strip().lstrip("#")
    region = os.environ.get("VALORANT_REGION", "eu").strip().lower() or "eu"
    platform = os.environ.get("VALORANT_PLATFORM", "pc").strip().lower() or "pc"
    force = os.environ.get("FORCE_UPDATE", "false").lower() == "true"

    twitch_on = is_twitch_live(TWITCH_CHANNEL)
    kick_on = False if twitch_on else is_kick_live(KICK_CHANNEL)
    print(f"Estado directo -> Twitch: {twitch_on} | Kick: {kick_on} | Force: {force}")

    if not (twitch_on or kick_on or force):
        print("Leviathan está offline. No se actualiza el embed.")
        return

    data = fetch_valorant_mmr(api_key, region, platform, riot_name, riot_tag)
    embed = build_embed(data, riot_name, riot_tag)

    channel_id = find_elo_channel_id(bot_token, guild_id)
    msg_id = find_bot_embed_message_id(bot_token, channel_id)
    payload = {"embeds": [embed]}

    if msg_id:
        discord_api("PATCH", f"/channels/{channel_id}/messages/{msg_id}", bot_token, payload)
        print(f"✅ Embed editado correctamente (mensaje {msg_id}).")
    else:
        discord_api("POST", f"/channels/{channel_id}/messages", bot_token, payload)
        print("✅ Embed publicado por primera vez.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"❌ Error: {exc}", file=sys.stderr)
        sys.exit(1)

