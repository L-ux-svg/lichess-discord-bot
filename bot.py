import os
import json
import asyncio
import logging
from datetime import datetime, timezone

import aiohttp
import aiosqlite
import discord
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv

load_dotenv()

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
DEV_GUILD_ID = os.getenv("DEV_GUILD_ID", "").strip()
POLL_MINUTES = max(5, int(os.getenv("POLL_MINUTES", "10")))
DB_PATH = os.getenv("DB_PATH", "lichess_bot.db")
USER_AGENT = os.getenv("LICHESS_USER_AGENT", "DiscordLichessStatsBot/1.0 (personal Discord bot)")
LICHESS_API = "https://lichess.org/api"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s"
)
log = logging.getLogger("lichess-bot")

INTENTS = discord.Intents.default()
bot = commands.Bot(command_prefix="!", intents=INTENTS)
api_lock = asyncio.Lock()
http: aiohttp.ClientSession | None = None

SPEEDS = {
    "bullet": "Bullet",
    "blitz": "Blitz",
    "rapid": "Rapide",
    "classical": "Classique",
    "correspondence": "Correspondance",
    "chess960": "Chess960",
    "puzzle": "Puzzles",
}
RESULT_LABELS = {
    "win": "Victoire",
    "loss": "Défaite",
    "draw": "Nulle",
    "stalemate": "Pat",
    "timeout": "Temps écoulé",
    "resign": "Abandon",
    "outoftime": "Temps écoulé",
    "cheat": "Triche détectée",
    "noStart": "Partie non commencée",
    "unknown": "Inconnu",
}


async def db_execute(query, params=()):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(query, params)
        await db.commit()


async def db_fetchall(query, params=()):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(query, params) as cur:
            return await cur.fetchall()


async def db_fetchone(query, params=()):
    rows = await db_fetchall(query, params)
    return rows[0] if rows else None


async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS players (
                guild_id INTEGER NOT NULL,
                discord_id INTEGER NOT NULL,
                lichess_username TEXT NOT NULL,
                notifications INTEGER NOT NULL DEFAULT 1,
                last_game_id TEXT,
                last_ratings TEXT,
                PRIMARY KEY (guild_id, discord_id),
                UNIQUE (guild_id, lichess_username)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                guild_id INTEGER PRIMARY KEY,
                notification_channel_id INTEGER
            )
        """)
        await db.commit()


async def lichess_get(path, params=None, accept="application/json"):
    """Single-request-at-a-time API access, with a pause after HTTP 429."""
    global http
    if http is None or http.closed:
        raise RuntimeError("Session HTTP non initialisée")
    headers = {"User-Agent": USER_AGENT, "Accept": accept}
    async with api_lock:
        async with http.get(f"{LICHESS_API}{path}", params=params, headers=headers) as resp:
            if resp.status == 429:
                raise RuntimeError("Lichess limite temporairement les requêtes (HTTP 429). Réessaie dans une minute.")
            if resp.status == 404:
                raise ValueError("Compte ou ressource Lichess introuvable.")
            if resp.status >= 400:
                body = (await resp.text())[:300]
                raise RuntimeError(f"Erreur Lichess HTTP {resp.status}: {body}")
            content = await resp.text()
            return content


async def get_profile(username):
    raw = await lichess_get(f"/user/{username}")
    return json.loads(raw)


async def get_games(username, max_games=10):
    raw = await lichess_get(
        f"/games/user/{username}",
        params={"max": max_games, "sort": "date", "opening": "true"},
        accept="application/x-ndjson"
    )
    games = []
    for line in raw.splitlines():
        if line.strip():
            try:
                games.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return games


def rating_text(profile):
    perfs = profile.get("perfs", {})
    lines = []
    for key in ("bullet", "blitz", "rapid", "classical", "correspondence"):
        item = perfs.get(key)
        if item and item.get("rating") is not None:
            prog = item.get("prog", 0)
            sign = "+" if prog > 0 else ""
            lines.append(f"**{SPEEDS[key]} :** {item['rating']} ({sign}{prog})")
    return "\n".join(lines) or "Aucun classement disponible."


def get_player_result(game, username):
    players = game.get("players", {})
    me = players.get("white", {}) if players.get("white", {}).get("user", {}).get("name", "").lower() == username.lower() else players.get("black", {})
    return me.get("result", "unknown")


def format_game(game, username):
    players = game.get("players", {})
    white = players.get("white", {}).get("user", {}).get("name", "Anonyme")
    black = players.get("black", {}).get("user", {}).get("name", "Anonyme")
    me_color = "white" if white.lower() == username.lower() else "black"
    result = players.get(me_color, {}).get("result", "unknown")
    label = RESULT_LABELS.get(result, result)
    speed = game.get("speed", "Partie")
    opening = game.get("opening", {}).get("name", "")
    game_id = game.get("id", "")
    link = f"https://lichess.org/{game_id}" if game_id else "https://lichess.org"
    date_ms = game.get("createdAt")
    date = datetime.fromtimestamp(date_ms / 1000, tz=timezone.utc).strftime("%d/%m/%Y %H:%M UTC") if date_ms else "Date inconnue"
    suffix = f" — {opening}" if opening else ""
    return f"• **{white}** vs **{black}** — {label} ({speed}){suffix}\n  {date} · [Voir la partie]({link})"


def make_profile_embed(profile):
    username = profile.get("username", "Inconnu")
    perfs = profile.get("perfs", {})
    total_games = sum(v.get("games", 0) for v in perfs.values() if isinstance(v, dict))
    count = profile.get("count", {})
    wins = count.get("win", 0)
    losses = count.get("loss", 0)
    draws = count.get("draw", 0)
    embed = discord.Embed(
        title=f"♟️ Profil Lichess — {username}",
        url=f"https://lichess.org/@/{username}",
        color=discord.Color.green()
    )
    embed.description = rating_text(profile)
    embed.add_field(name="Parties (tous formats)", value=str(total_games), inline=True)
    embed.add_field(name="Victoires / défaites / nulles", value=f"{wins} / {losses} / {draws}", inline=True)
    if profile.get("title"):
        embed.add_field(name="Titre", value=profile["title"], inline=True)
    if profile.get("online") is not None:
        embed.add_field(name="Statut", value="En ligne" if profile["online"] else "Hors ligne", inline=True)
    created = profile.get("createdAt")
    if created:
        embed.set_footer(text="Compte créé le " + datetime.fromtimestamp(created / 1000, tz=timezone.utc).strftime("%d/%m/%Y"))
    return embed


async def linked_player(guild_id, discord_id):
    return await db_fetchone(
        "SELECT * FROM players WHERE guild_id=? AND discord_id=?",
        (guild_id, discord_id)
    )


async def post_notification(guild_id, message, embed=None):
    row = await db_fetchone("SELECT notification_channel_id FROM settings WHERE guild_id=?", (guild_id,))
    if not row or not row["notification_channel_id"]:
        return
    channel = bot.get_channel(row["notification_channel_id"])
    if channel is None:
        try:
            channel = await bot.fetch_channel(row["notification_channel_id"])
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return
    try:
        await channel.send(content=message, embed=embed)
    except discord.HTTPException:
        log.exception("Impossible d'envoyer une notification dans le serveur %s", guild_id)


@bot.event
async def on_ready():
    log.info("Connecté en tant que %s (%s)", bot.user, bot.user.id)
    if not poll_players.is_running():
        poll_players.start()


async def setup_hook():
    await init_db()
    if DEV_GUILD_ID.isdigit():
        guild = discord.Object(id=int(DEV_GUILD_ID))
        bot.tree.copy_global_to(guild=guild)
        await bot.tree.sync(guild=guild)
        log.info("Commandes synchronisées sur le serveur de développement.")
    else:
        await bot.tree.sync()
        log.info("Commandes globales synchronisées (leur apparition peut prendre un peu de temps).")


# setup_hook est un point d’extension de discord.py, pas un événement Discord.
bot.setup_hook = setup_hook


@bot.tree.command(name="profil", description="Affiche le profil et les classements Lichess d'un joueur.")
@app_commands.describe(joueur="Pseudo Lichess (sans @)")
async def profil(interaction: discord.Interaction, joueur: str):
    await interaction.response.defer(thinking=True)
    try:
        profile = await get_profile(joueur.strip())
        await interaction.followup.send(embed=make_profile_embed(profile))
    except Exception as exc:
        await interaction.followup.send(f"Impossible de récupérer ce profil : {exc}", ephemeral=True)


@bot.tree.command(name="lier", description="Associe ton compte Discord à ton pseudo Lichess.")
@app_commands.describe(pseudo="Ton pseudo exact sur Lichess")
async def lier(interaction: discord.Interaction, pseudo: str):
    await interaction.response.defer(ephemeral=True, thinking=True)
    username = pseudo.strip()
    try:
        profile = await get_profile(username)
        canonical = profile.get("username", username)
        existing = await db_fetchone(
            "SELECT discord_id FROM players WHERE guild_id=? AND lichess_username=?",
            (interaction.guild_id, canonical)
        )
        if existing and existing["discord_id"] != interaction.user.id:
            await interaction.followup.send("Ce compte Lichess est déjà associé à un autre membre de ce serveur.", ephemeral=True)
            return
        await db_execute("""
            INSERT INTO players (guild_id, discord_id, lichess_username)
            VALUES (?, ?, ?)
            ON CONFLICT(guild_id, discord_id)
            DO UPDATE SET lichess_username=excluded.lichess_username, notifications=1
        """, (interaction.guild_id, interaction.user.id, canonical))
        await interaction.followup.send(
            f"Ton compte Discord est maintenant associé à **{canonical}**. "
            "Le suivi Elo et les notifications sont activés si un salon est configuré.",
            ephemeral=True
        )
    except Exception as exc:
        await interaction.followup.send(f"Association impossible : {exc}", ephemeral=True)


@bot.tree.command(name="classement", description="Classe les membres inscrits selon leur Elo.")
@app_commands.describe(format="Format utilisé pour le classement")
@app_commands.choices(format=[
    app_commands.Choice(name="Bullet", value="bullet"),
    app_commands.Choice(name="Blitz", value="blitz"),
    app_commands.Choice(name="Rapide", value="rapid"),
    app_commands.Choice(name="Classique", value="classical"),
])
async def classement(interaction: discord.Interaction, format: app_commands.Choice[str] = None):
    await interaction.response.defer(thinking=True)
    perf = format.value if format else "blitz"
    players = await db_fetchall(
        "SELECT discord_id, lichess_username FROM players WHERE guild_id=?",
        (interaction.guild_id,)
    )
    if not players:
        await interaction.followup.send("Personne n'est encore inscrit. Utilise `/lier`.")
        return
    ranked = []
    errors = 0
    for player in players:
        try:
            profile = await get_profile(player["lichess_username"])
            rating = profile.get("perfs", {}).get(perf, {}).get("rating")
            if rating is not None:
                ranked.append((rating, player["discord_id"], player["lichess_username"]))
        except Exception:
            errors += 1
    ranked.sort(reverse=True)
    if not ranked:
        await interaction.followup.send("Aucun classement disponible pour ce format.")
        return
    lines = []
    for i, (rating, discord_id, username) in enumerate(ranked[:20], 1):
        lines.append(f"**{i}.** <@{discord_id}> — **{rating}** Elo (`{username}`)")
    embed = discord.Embed(title=f"🏆 Classement {SPEEDS[perf]}", description="\n".join(lines), color=discord.Color.gold())
    if errors:
        embed.set_footer(text=f"{errors} compte(s) n'ont pas pu être actualisés.")
    await interaction.followup.send(embed=embed)


@bot.tree.command(name="parties", description="Affiche les dernières parties d'un joueur Lichess.")
@app_commands.describe(joueur="Pseudo Lichess", nombre="Nombre de parties (1 à 10)")
async def parties(interaction: discord.Interaction, joueur: str, nombre: app_commands.Range[int, 1, 10] = 5):
    await interaction.response.defer(thinking=True)
    try:
        games = await get_games(joueur.strip(), nombre)
        if not games:
            await interaction.followup.send("Aucune partie récente trouvée.")
            return
        lines = [format_game(game, joueur.strip()) for game in games]
        embed = discord.Embed(title=f"♟️ Dernières parties — {joueur}", description="\n\n".join(lines), color=discord.Color.blurple())
        await interaction.followup.send(embed=embed)
    except Exception as exc:
        await interaction.followup.send(f"Impossible de récupérer les parties : {exc}", ephemeral=True)


@bot.tree.command(name="stats", description="Donne des statistiques détaillées sur les parties récentes.")
@app_commands.describe(joueur="Pseudo Lichess")
async def stats(interaction: discord.Interaction, joueur: str):
    await interaction.response.defer(thinking=True)
    try:
        profile = await get_profile(joueur.strip())
        games = await get_games(joueur.strip(), 30)
        wins = draws = losses = 0
        speeds = {}
        openings = {}
        for game in games:
            players = game.get("players", {})
            white = players.get("white", {}).get("user", {}).get("name", "")
            color = "white" if white.lower() == joueur.lower() else "black"
            result = players.get(color, {}).get("result", "unknown")
            if result == "win":
                wins += 1
            elif result == "draw":
                draws += 1
            elif result == "loss":
                losses += 1
            speed = game.get("speed", "inconnu")
            speeds[speed] = speeds.get(speed, 0) + 1
            opening = game.get("opening", {}).get("name")
            if opening:
                openings[opening] = openings.get(opening, 0) + 1
        total = len(games)
        winrate = (wins / total * 100) if total else 0
        embed = make_profile_embed(profile)
        embed.title = f"📊 Statistiques — {profile.get('username', joueur)}"
        embed.add_field(name=f"Sur les {total} dernières parties", value=f"🏆 {wins} victoires · 🤝 {draws} nulles · ❌ {losses} défaites\nTaux de victoire : **{winrate:.1f}%**", inline=False)
        if speeds:
            embed.add_field(name="Formats joués", value="\n".join(f"{k}: {v}" for k, v in sorted(speeds.items(), key=lambda x: -x[1])), inline=True)
        if openings:
            top = sorted(openings.items(), key=lambda x: -x[1])[:5]
            embed.add_field(name="Ouvertures fréquentes", value="\n".join(f"{name}: {n}" for name, n in top), inline=True)
        embed.set_footer(text="Analyse calculée sur les 30 dernières parties disponibles.")
        await interaction.followup.send(embed=embed)
    except Exception as exc:
        await interaction.followup.send(f"Impossible de calculer les statistiques : {exc}", ephemeral=True)


@bot.tree.command(name="suivre", description="Active le suivi automatique de ton Elo et de tes nouvelles parties.")
async def suivre(interaction: discord.Interaction):
    row = await linked_player(interaction.guild_id, interaction.user.id)
    if not row:
        await interaction.response.send_message("Associe d'abord ton compte avec `/lier`.", ephemeral=True)
        return
    await db_execute(
        "UPDATE players SET notifications=1 WHERE guild_id=? AND discord_id=?",
        (interaction.guild_id, interaction.user.id)
    )
    await interaction.response.send_message("Suivi activé ! Configure un salon avec `/notifications`.", ephemeral=True)


@bot.tree.command(name="notifications", description="Définit le salon où le bot annonce les nouvelles parties et évolutions Elo.")
@app_commands.checks.has_permissions(manage_guild=True)
@app_commands.describe(salon="Salon textuel de destination")
async def notifications(interaction: discord.Interaction, salon: discord.TextChannel):
    await db_execute("""
        INSERT INTO settings (guild_id, notification_channel_id) VALUES (?, ?)
        ON CONFLICT(guild_id) DO UPDATE SET notification_channel_id=excluded.notification_channel_id
    """, (interaction.guild_id, salon.id))
    await interaction.response.send_message(f"Les notifications seront envoyées dans {salon.mention}.", ephemeral=True)


@bot.tree.command(name="delier", description="Retire l'association entre ton compte Discord et Lichess.")
async def delier(interaction: discord.Interaction):
    await db_execute("DELETE FROM players WHERE guild_id=? AND discord_id=?", (interaction.guild_id, interaction.user.id))
    await interaction.response.send_message("Association supprimée.", ephemeral=True)


@tasks.loop(minutes=POLL_MINUTES)
async def poll_players():
    rows = await db_fetchall("SELECT * FROM players WHERE notifications=1")
    for row in rows:
        guild_id = row["guild_id"]
        username = row["lichess_username"]
        try:
            profile = await get_profile(username)
            perfs = profile.get("perfs", {})
            ratings = {
                k: v.get("rating")
                for k, v in perfs.items()
                if isinstance(v, dict) and v.get("rating") is not None
            }
            old_ratings = json.loads(row["last_ratings"]) if row["last_ratings"] else {}
            if old_ratings:
                changes = []
                for key, new_rating in ratings.items():
                    old_rating = old_ratings.get(key)
                    if old_rating is not None and new_rating != old_rating:
                        delta = new_rating - old_rating
                        changes.append(f"{SPEEDS.get(key, key)} : **{new_rating}** ({delta:+d})")
                if changes:
                    await post_notification(
                        guild_id,
                        f"📈 **Évolution Elo de {username}**\n" + "\n".join(changes)
                    )
            await db_execute(
                "UPDATE players SET last_ratings=? WHERE guild_id=? AND discord_id=?",
                (json.dumps(ratings), guild_id, row["discord_id"])
            )

            games = await get_games(username, 5)
            if games:
                newest_id = games[0].get("id")
                old_id = row["last_game_id"]
                if old_id and newest_id and newest_id != old_id:
                    new_games = []
                    for game in games:
                        if game.get("id") == old_id:
                            break
                        new_games.append(game)
                    for game in reversed(new_games):
                        await post_notification(guild_id, f"🆕 Nouvelle partie de **{username}**\n{format_game(game, username)}")
                if newest_id and newest_id != old_id:
                    await db_execute(
                        "UPDATE players SET last_game_id=? WHERE guild_id=? AND discord_id=?",
                        (newest_id, guild_id, row["discord_id"])
                    )
        except Exception as exc:
            log.warning("Suivi de %s impossible : %s", username, exc)
            if "HTTP 429" in str(exc):
                await asyncio.sleep(60)


@poll_players.before_loop
async def before_poll():
    await bot.wait_until_ready()


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if isinstance(error, app_commands.MissingPermissions):
        message = "Tu dois avoir la permission **Gérer le serveur** pour utiliser cette commande."
    else:
        log.exception("Erreur de commande", exc_info=error)
        message = "Une erreur est survenue pendant l'exécution de la commande."
    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(message, ephemeral=True)


async def main():
    global http
    if not DISCORD_TOKEN:
        raise RuntimeError("DISCORD_TOKEN est absent. Copie .env.example vers .env et ajoute ton token Discord.")
    timeout = aiohttp.ClientTimeout(total=25)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        http = session
        await bot.start(DISCORD_TOKEN)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Arrêt du bot.")
