"""공동 작업 인증 봇.

한 디스코드 서버(GUILD_ID)에 고정되어, 그 서버 멤버의 wplace 계정을 확인하고 공동 작업
서버 토큰을 발급·회수한다. 미르봇의 방식을 따른다: 본인이 칠한 픽셀의 공유 링크를 받아
그 칸을 칠한 계정을 wplace에서 조회하고, 관리자가 검토 채널에서 승인/거절한다.

- 승인된 첫 계정이 '공동 작업 계정'(active)이 되고, 그 계정에 묶인 토큰을 DM으로 받는다.
- 이후 등록하는 계정은 '추가 계정'(자진 신고)으로 기록만 된다. 토큰은 나오지 않는다.
- 밴/탈퇴/역할 회수 시 그 사람의 토큰이 전부 회수되고 실시간 연결도 끊긴다.
- 다른 서버에 초대되면 바로 나간다.
"""
from __future__ import annotations

import logging
import os
import sys

import discord
from discord import app_commands
from discord.ext import commands, tasks

import wplace
from caelestis_api import CaelestisAdmin, CaelestisError
from store import Account, Conflict, Store

log = logging.getLogger("collab-bot")


# --- 설정 -------------------------------------------------------------------------------------

def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        sys.exit(f"환경변수 {name}가 필요합니다 (.env.example 참고)")
    return value


def _optional_id(name: str) -> int | None:
    value = os.getenv(name, "").strip()
    return int(value) if value else None


TOKEN = _required("DISCORD_TOKEN")
GUILD_ID = int(_required("GUILD_ID"))
REVIEW_CHANNEL_ID = int(_required("REVIEW_CHANNEL_ID"))
LOG_CHANNEL_ID = _optional_id("LOG_CHANNEL_ID")
MEMBER_ROLE_ID = _optional_id("MEMBER_ROLE_ID")
ADMIN_ROLE_ID = _optional_id("ADMIN_ROLE_ID")
PUBLIC_ORIGIN = _required("PUBLIC_ORIGIN").rstrip("/")
SERVICE_NAME = os.getenv("SERVICE_NAME", "공동 작업")
CAELESTIS_API = os.getenv("CAELESTIS_API", "http://backend:3000/backend")
CAELESTIS_ADMIN_TOKEN = _required("CAELESTIS_ADMIN_TOKEN")
DB_PATH = os.getenv("DB_PATH", "/data/bot.sqlite")
REVOKE_ON_ROLE_LOSS = os.getenv("REVOKE_ON_ROLE_LOSS", "true").lower() != "false"
AUDIT_KEEP_DAYS = int(os.getenv("AUDIT_KEEP_DAYS", "30"))

GUILD = discord.Object(id=GUILD_ID)
NO_PINGS = discord.AllowedMentions.none()
BUTTON_PREFIX = "collab:"

intents = discord.Intents.default()
intents.members = True  # 탈퇴·역할 변경 감지(개발자 포털에서 Server Members Intent를 켜야 함)
bot = commands.Bot(command_prefix=commands.when_mentioned, intents=intents)
store = Store(DB_PATH)
api = CaelestisAdmin(CAELESTIS_API, CAELESTIS_ADMIN_TOKEN)


# --- 공통 도우미 -------------------------------------------------------------------------------

def is_admin(member: discord.abc.User) -> bool:
    if not isinstance(member, discord.Member):
        return False
    if ADMIN_ROLE_ID is not None and any(r.id == ADMIN_ROLE_ID for r in member.roles):
        return True
    return member.guild_permissions.manage_guild


def has_member_role(member: discord.Member) -> bool:
    return MEMBER_ROLE_ID is None or any(r.id == MEMBER_ROLE_ID for r in member.roles)


def account_line(acc: Account) -> str:
    label = {"active": "공동 작업 계정", "reported": "추가 계정(신고)", "pending": "검토 대기"}[acc.status]
    return f"`{acc.name}` #{acc.wplace_id} · {label}"


async def log_event(text: str) -> None:
    log.info(text)
    if LOG_CHANNEL_ID is None:
        return
    channel = bot.get_channel(LOG_CHANNEL_ID)
    if isinstance(channel, discord.abc.Messageable):
        try:
            await channel.send(text, allowed_mentions=NO_PINGS)
        except discord.HTTPException:
            log.warning("로그 채널 전송 실패")


async def revoke_all(discord_id: str, reason: str, actor: str, scope: str | None = None) -> int:
    """그 사람의 살아 있는 토큰을 모두(또는 scope만) 회수. 회수한 개수."""
    count = 0
    for token in store.live_tokens(discord_id):
        if scope is not None and token.scope != scope:
            continue
        try:
            await api.revoke(token.token_hash)
        except CaelestisError as error:
            log.error("토큰 회수 실패 %s: %s", token.token_hash[:8], error)
            continue
        store.mark_revoked(token.token_hash)
        count += 1
    if count:
        store.audit(actor, "revoke", discord_id, f"{count}개, {reason}")
    return count


def token_dm(acc: Account, token: str, scope: str) -> str:
    role = "관리자 토큰" if scope == "admin" else "공동 작업 토큰"
    return (
        f"**{SERVICE_NAME} {role}**\n"
        f"wplace 계정: `{acc.name}` #{acc.wplace_id}\n\n"
        f"1. 유저스크립트 설치(Tampermonkey 또는 Violentmonkey 필요): {PUBLIC_ORIGIN}/install/userscript.user.js\n"
        f"2. wplace.live에서 유저스크립트 설정을 열고 서버 추가: `{PUBLIC_ORIGIN}/backend`\n"
        f"3. 아래 토큰을 입력하세요.\n||{token}||\n\n"
        "이 토큰은 위 wplace 계정 전용이라 다른 계정으로는 접속되지 않아요. 남에게 보여주지 마세요. "
        "유출됐다면 서버에서 `/토큰재발급`을 쓰면 이전 토큰은 바로 막혀요."
    )


async def issue_token(user: discord.abc.User, acc: Account, scope: str, actor: str) -> str | None:
    """같은 scope의 기존 토큰을 회수하고 새로 발급해 DM으로 보낸다. 실패 사유 또는 None."""
    try:
        minted = await api.mint(acc.name, acc.wplace_id, scope)
    except CaelestisError as error:
        return str(error)
    store.add_token(minted.token_hash, acc.wplace_id, str(user.id), scope)
    try:
        await user.send(token_dm(acc, minted.token, scope))
    except discord.HTTPException:
        # DM이 막혀 있으면 아무도 받지 못한 토큰이 남지 않게 바로 회수한다.
        try:
            await api.revoke(minted.token_hash)
            store.mark_revoked(minted.token_hash)
        except CaelestisError:
            log.error("DM 실패 후 회수도 실패 %s", minted.token_hash[:8])
        return "DM을 보낼 수 없어요(서버 멤버 DM 허용을 켜 주세요)"
    # 새 토큰이 전달된 뒤에야 이전 토큰을 끊는다.
    for old in store.live_tokens(str(user.id)):
        if old.scope == scope and old.token_hash != minted.token_hash:
            try:
                await api.revoke(old.token_hash)
                store.mark_revoked(old.token_hash)
            except CaelestisError as error:
                log.error("이전 토큰 회수 실패: %s", error)
    store.audit(actor, f"issue:{scope}", str(user.id), f"wplace {acc.wplace_id}")
    return None


async def refuse_if_blocked(interaction: discord.Interaction) -> bool:
    """밴·역할 미보유면 안내하고 True."""
    member = interaction.user
    if store.ban_of(str(member.id)) is not None:
        await interaction.followup.send("이용이 제한된 계정이에요. 관리자에게 문의하세요.", ephemeral=True)
        return True
    if isinstance(member, discord.Member) and not has_member_role(member):
        await interaction.followup.send("공동 작업 이용 역할이 있어야 해요.", ephemeral=True)
        return True
    return False


# --- 멤버 명령어 -------------------------------------------------------------------------------

@bot.tree.command(name="계정등록", description="본인이 칠한 픽셀의 공유 링크로 wplace 계정을 등록합니다")
@app_commands.describe(링크="본인이 직접 칠한 칸의 wplace 공유 링크", 스크린샷="(선택) 그 칸을 칠한 화면")
@app_commands.guild_only()
async def register(interaction: discord.Interaction, 링크: str, 스크린샷: discord.Attachment | None = None):
    await interaction.response.defer(ephemeral=True)
    if await refuse_if_blocked(interaction):
        return
    coords = wplace.parse_link(링크)
    if coords is None:
        await interaction.followup.send("wplace.live 공유 링크(`?lat=..&lng=..`)가 아니에요.", ephemeral=True)
        return
    painter = await wplace.fetch_painter(coords)
    if painter is None:
        await interaction.followup.send(
            "그 칸을 칠한 계정을 찾지 못했어요. 본인이 직접 칠한 칸의 링크인지 확인해 주세요.", ephemeral=True
        )
        return
    me = str(interaction.user.id)
    existing = store.account(painter.wplace_id)
    if existing is not None and existing.discord_id == me and existing.status != "pending":
        await interaction.followup.send(f"이미 등록된 계정이에요: {account_line(existing)}", ephemeral=True)
        return
    try:
        acc = store.request_account(me, painter.wplace_id, painter.name, coords.as_text())
    except Conflict:
        await interaction.followup.send(
            "이 wplace 계정은 이미 다른 디스코드 계정에 연결돼 있어요. 관리자에게 문의하세요.", ephemeral=True
        )
        await log_event(f"⚠️ {interaction.user.mention}가 다른 사람에게 연결된 wplace #{painter.wplace_id} 등록을 시도")
        return

    others = [a for a in store.accounts_of(me) if a.wplace_id != acc.wplace_id]
    kind = "추가 계정(자진 신고) · 토큰 없음" if any(a.status == "active" for a in others) else "공동 작업 계정"
    lines = [
        f"**계정 등록 요청** · {kind}",
        f"디스코드: {interaction.user.mention} (`{interaction.user}` · {me})",
        f"칠한 계정: `{painter.name}` #{painter.wplace_id}",
        f"픽셀: {wplace.canonical_link(링크)} (타일 {coords.as_text()})",
    ]
    if others:
        lines.append("이 사람의 다른 계정: " + ", ".join(account_line(a) for a in others))
    lines.append("링크만으로는 남이 칠한 칸을 낼 수도 있어요. 스크린샷·정황을 보고 판단해 주세요.")
    view = discord.ui.View(timeout=None)
    view.add_item(discord.ui.Button(label="승인", style=discord.ButtonStyle.success,
                                    custom_id=f"{BUTTON_PREFIX}approve:{acc.wplace_id}"))
    view.add_item(discord.ui.Button(label="거절", style=discord.ButtonStyle.danger,
                                    custom_id=f"{BUTTON_PREFIX}reject:{acc.wplace_id}"))
    channel = bot.get_channel(REVIEW_CHANNEL_ID)
    if not isinstance(channel, discord.abc.Messageable):
        await interaction.followup.send("검토 채널을 찾을 수 없어요. 관리자에게 알려 주세요.", ephemeral=True)
        return
    files = [await 스크린샷.to_file()] if 스크린샷 is not None else []
    await channel.send("\n".join(lines), view=view, files=files, allowed_mentions=NO_PINGS)
    store.audit(me, "request", str(acc.wplace_id), kind)
    await interaction.followup.send(
        f"`{painter.name}` #{painter.wplace_id} 등록을 요청했어요. 관리자가 승인하면 DM으로 알려 드려요.",
        ephemeral=True,
    )


@bot.tree.command(name="내계정", description="내 wplace 계정 등록 상태를 봅니다")
@app_commands.guild_only()
async def my_accounts(interaction: discord.Interaction):
    me = str(interaction.user.id)
    accounts = store.accounts_of(me)
    tokens = store.live_tokens(me)
    if not accounts:
        text = "등록된 계정이 없어요. `/계정등록`으로 시작하세요."
    else:
        text = "\n".join(account_line(a) for a in accounts)
        text += f"\n유효한 토큰: {len(tokens)}개"
    if store.ban_of(me) is not None:
        text += "\n⛔ 이용 제한 상태예요."
    await interaction.response.send_message(text, ephemeral=True)


@bot.tree.command(name="토큰재발급", description="공동 작업 토큰을 새로 받습니다(이전 토큰은 막힘)")
@app_commands.guild_only()
async def reissue(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    if await refuse_if_blocked(interaction):
        return
    acc = store.active_account(str(interaction.user.id))
    if acc is None:
        await interaction.followup.send("승인된 공동 작업 계정이 없어요. `/계정등록`부터 해 주세요.", ephemeral=True)
        return
    error = await issue_token(interaction.user, acc, "report", str(interaction.user.id))
    await interaction.followup.send(error or "DM으로 새 토큰을 보냈어요.", ephemeral=True)


@bot.tree.command(name="계정해제", description="내 wplace 계정 연결을 지웁니다")
@app_commands.describe(번호="해제할 wplace 고유번호")
@app_commands.guild_only()
async def release(interaction: discord.Interaction, 번호: int):
    me = str(interaction.user.id)
    acc = store.account(번호)
    if acc is None or acc.discord_id != me:
        await interaction.response.send_message("내 계정 목록에 없는 번호예요.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    for token in store.live_tokens(me, 번호):
        try:
            await api.revoke(token.token_hash)
            store.mark_revoked(token.token_hash)
        except CaelestisError as error:
            await interaction.followup.send(f"토큰 회수에 실패해 해제를 멈췄어요: {error}", ephemeral=True)
            return
    store.remove_account(me, 번호)
    store.audit(me, "release", str(번호))
    await interaction.followup.send(f"`{acc.name}` #{번호} 연결을 지웠어요.", ephemeral=True)
    await log_event(f"🗑️ {interaction.user.mention}가 wplace #{번호} 연결을 해제")


# --- 관리자 명령어 -----------------------------------------------------------------------------

admin = app_commands.Group(
    name="관리", description="공동 작업 관리자 명령어", guild_only=True,
    default_permissions=discord.Permissions(manage_guild=True),
)


async def admin_only(interaction: discord.Interaction) -> bool:
    if is_admin(interaction.user):
        return True
    await interaction.response.send_message("관리자만 쓸 수 있어요.", ephemeral=True)
    return False


@admin.command(name="계정조회", description="디스코드 사용자의 wplace 계정·토큰·제한 상태")
async def admin_lookup(interaction: discord.Interaction, 사용자: discord.User):
    if not await admin_only(interaction):
        return
    uid = str(사용자.id)
    accounts = store.accounts_of(uid)
    tokens = store.live_tokens(uid)
    ban = store.ban_of(uid)
    lines = [f"**{사용자}** ({uid})"]
    lines += [account_line(a) for a in accounts] or ["등록된 계정 없음"]
    lines.append("유효한 토큰: " + (", ".join(f"{t.scope}(#{t.wplace_id})" for t in tokens) or "없음"))
    if ban is not None:
        lines.append(f"⛔ 이용 제한: {ban['reason']}")
    store.audit(str(interaction.user.id), "lookup", uid)
    await interaction.response.send_message("\n".join(lines), ephemeral=True, allowed_mentions=NO_PINGS)


@admin.command(name="번호조회", description="wplace 고유번호가 어느 디스코드 계정에 연결돼 있는지")
async def admin_lookup_id(interaction: discord.Interaction, 번호: int):
    if not await admin_only(interaction):
        return
    acc = store.account(번호)
    store.audit(str(interaction.user.id), "lookup-id", str(번호))
    text = "연결된 디스코드 계정이 없어요." if acc is None else f"<@{acc.discord_id}> ({acc.discord_id}) · {account_line(acc)}"
    await interaction.response.send_message(text, ephemeral=True, allowed_mentions=NO_PINGS)


@admin.command(name="밴", description="공동 작업 이용 제한: 토큰 전부 회수(선택: 디스코드 서버 밴)")
@app_commands.describe(사유="기록에 남길 사유", 디스코드밴="디스코드 서버에서도 밴할지")
async def admin_ban(interaction: discord.Interaction, 사용자: discord.User, 사유: str, 디스코드밴: bool = False):
    if not await admin_only(interaction):
        return
    await interaction.response.defer(ephemeral=True)
    uid, actor = str(사용자.id), str(interaction.user.id)
    store.ban(uid, 사유, actor)
    store.audit(actor, "ban", uid, 사유)
    revoked = await revoke_all(uid, "밴", actor)
    note = ""
    if 디스코드밴 and interaction.guild is not None:
        try:
            await interaction.guild.ban(사용자, reason=f"{interaction.user}: {사유}", delete_message_seconds=0)
            note = " · 디스코드 서버 밴 완료"
        except discord.HTTPException:
            note = " · 디스코드 밴 실패(봇에 멤버 차단 권한이 있는지 확인)"
    await interaction.followup.send(f"{사용자} 이용 제한, 토큰 {revoked}개 회수{note}", ephemeral=True)
    await log_event(f"⛔ {사용자.mention} 이용 제한 ({사유}) · 처리: {interaction.user.mention}{note}")


@admin.command(name="밴해제", description="공동 작업 이용 제한 해제(토큰은 다시 받아야 함)")
async def admin_unban(interaction: discord.Interaction, 사용자: discord.User):
    if not await admin_only(interaction):
        return
    ok = store.unban(str(사용자.id))
    store.audit(str(interaction.user.id), "unban", str(사용자.id))
    await interaction.response.send_message("해제했어요." if ok else "제한 상태가 아니었어요.", ephemeral=True)
    if ok:
        await log_event(f"✅ {사용자.mention} 이용 제한 해제 · 처리: {interaction.user.mention}")


@admin.command(name="토큰회수", description="사용자의 토큰을 전부 회수")
async def admin_revoke(interaction: discord.Interaction, 사용자: discord.User):
    if not await admin_only(interaction):
        return
    await interaction.response.defer(ephemeral=True)
    revoked = await revoke_all(str(사용자.id), "관리자 회수", str(interaction.user.id))
    await interaction.followup.send(f"토큰 {revoked}개를 회수했어요.", ephemeral=True)
    await log_event(f"🔒 {사용자.mention} 토큰 {revoked}개 회수 · 처리: {interaction.user.mention}")


@admin.command(name="관리자토큰", description="공동 작업 서버 관리자 토큰을 DM으로 발급(그 사람 wplace 계정에 묶임)")
async def admin_token(interaction: discord.Interaction, 사용자: discord.Member):
    if not await admin_only(interaction):
        return
    await interaction.response.defer(ephemeral=True)
    acc = store.active_account(str(사용자.id))
    if acc is None:
        await interaction.followup.send("그 사람의 승인된 공동 작업 계정이 없어요.", ephemeral=True)
        return
    if store.ban_of(str(사용자.id)) is not None:
        await interaction.followup.send("이용 제한 중인 사람이에요.", ephemeral=True)
        return
    error = await issue_token(사용자, acc, "admin", str(interaction.user.id))
    await interaction.followup.send(error or f"{사용자}에게 관리자 토큰을 보냈어요.", ephemeral=True)
    if error is None:
        await log_event(f"🛡️ {사용자.mention}에게 관리자 토큰 발급 · 처리: {interaction.user.mention}")


@admin.command(name="관리자해제", description="관리자 토큰만 회수")
async def admin_token_revoke(interaction: discord.Interaction, 사용자: discord.User):
    if not await admin_only(interaction):
        return
    await interaction.response.defer(ephemeral=True)
    revoked = await revoke_all(str(사용자.id), "관리자 해제", str(interaction.user.id), scope="admin")
    await interaction.followup.send(f"관리자 토큰 {revoked}개를 회수했어요.", ephemeral=True)


@admin.command(name="활성계정변경", description="그 사람의 다른 확인된 계정을 공동 작업 계정으로 바꿈")
async def admin_switch(interaction: discord.Interaction, 사용자: discord.Member, 번호: int):
    if not await admin_only(interaction):
        return
    await interaction.response.defer(ephemeral=True)
    uid, actor = str(사용자.id), str(interaction.user.id)
    try:
        store.set_active(uid, 번호, actor)
    except LookupError as error:
        await interaction.followup.send(str(error), ephemeral=True)
        return
    await revoke_all(uid, "활성 계정 변경", actor, scope="report")
    store.audit(actor, "switch", uid, str(번호))
    acc = store.active_account(uid)
    error = await issue_token(사용자, acc, "report", actor) if acc else "계정을 찾지 못함"
    await interaction.followup.send(error or "바꾸고 새 토큰을 DM으로 보냈어요.", ephemeral=True)


bot.tree.add_command(admin)


# --- 검토 버튼 ---------------------------------------------------------------------------------

@bot.event
async def on_interaction(interaction: discord.Interaction):
    if interaction.type != discord.InteractionType.component:
        return
    custom_id = (interaction.data or {}).get("custom_id", "")
    if not custom_id.startswith(BUTTON_PREFIX):
        return
    try:
        action, raw_id = custom_id[len(BUTTON_PREFIX):].split(":")
        wplace_id = int(raw_id)
    except ValueError:
        return
    if not is_admin(interaction.user):
        await interaction.response.send_message("관리자만 처리할 수 있어요.", ephemeral=True)
        return
    await interaction.response.defer()
    actor = str(interaction.user.id)
    acc = store.account(wplace_id)
    if acc is None or acc.status != "pending":
        result = "이미 처리됐거나 철회된 요청이에요."
    elif action == "approve":
        acc = store.approve(wplace_id, actor)
        store.audit(actor, "approve", str(wplace_id), acc.status)
        result = f"✅ {interaction.user.mention} 승인 · {account_line(acc)}"
        if acc.status == "active":
            user = bot.get_user(int(acc.discord_id)) or await bot.fetch_user(int(acc.discord_id))
            error = await issue_token(user, acc, "report", actor)
            result += f" · 토큰 발급 실패: {error}" if error else " · 토큰 DM 전송"
        await log_event(f"✅ <@{acc.discord_id}> wplace #{wplace_id} 승인 · 처리: {interaction.user.mention}")
    elif action == "reject":
        store.reject(wplace_id)
        store.audit(actor, "reject", str(wplace_id))
        result = f"❌ {interaction.user.mention} 거절"
        try:
            user = bot.get_user(int(acc.discord_id)) or await bot.fetch_user(int(acc.discord_id))
            await user.send(f"wplace #{wplace_id} 등록 요청이 거절됐어요. 자세한 내용은 관리자에게 문의하세요.")
        except discord.HTTPException:
            pass
    else:
        return
    original = interaction.message.content if interaction.message else ""
    await interaction.edit_original_response(content=f"{original}\n\n{result}", view=None, allowed_mentions=NO_PINGS)


# --- 디스코드 이벤트: 탈퇴·밴·역할 회수 시 자동 회수 ----------------------------------------------

@bot.event
async def on_member_remove(member: discord.Member):
    if member.guild.id != GUILD_ID:
        return
    revoked = await revoke_all(str(member.id), "서버 탈퇴", "discord")
    if revoked:
        await log_event(f"🚪 {member} 서버 탈퇴 · 토큰 {revoked}개 회수")


@bot.event
async def on_member_ban(guild: discord.Guild, user: discord.User):
    if guild.id != GUILD_ID:
        return
    if store.ban_of(str(user.id)) is None:
        store.ban(str(user.id), "디스코드 서버 밴", "discord")
        store.audit("discord", "ban", str(user.id), "디스코드 서버 밴")
    revoked = await revoke_all(str(user.id), "디스코드 밴", "discord")
    await log_event(f"⛔ {user} 디스코드 서버 밴 → 공동 작업 이용 제한, 토큰 {revoked}개 회수")


@bot.event
async def on_member_update(before: discord.Member, after: discord.Member):
    if after.guild.id != GUILD_ID or MEMBER_ROLE_ID is None or not REVOKE_ON_ROLE_LOSS:
        return
    if has_member_role(before) and not has_member_role(after):
        revoked = await revoke_all(str(after.id), "이용 역할 회수", "discord")
        if revoked:
            await log_event(f"🔒 {after} 이용 역할 회수 · 토큰 {revoked}개 회수")


@bot.event
async def on_guild_join(guild: discord.Guild):
    if guild.id != GUILD_ID:
        log.warning("고정 서버가 아닌 %s(%s)에서 나갑니다", guild.name, guild.id)
        await guild.leave()


@tasks.loop(hours=24)
async def prune_audit():
    removed = store.prune_audit(AUDIT_KEEP_DAYS)
    if removed:
        log.info("감사 기록 %d건 정리(%d일 경과)", removed, AUDIT_KEEP_DAYS)


@bot.event
async def setup_hook():
    bot.tree.copy_global_to(guild=GUILD)
    bot.tree.clear_commands(guild=None)
    await bot.tree.sync(guild=GUILD)
    await bot.tree.sync()  # 예전에 전역으로 올라간 명령어가 있으면 지운다
    prune_audit.start()


@bot.event
async def on_ready():
    for guild in list(bot.guilds):
        if guild.id != GUILD_ID:
            log.warning("고정 서버가 아닌 %s(%s)에서 나갑니다", guild.name, guild.id)
            await guild.leave()
    log.info("%s 로그인, 고정 서버 %s", bot.user, GUILD_ID)


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    log.exception("명령어 오류", exc_info=error)
    message = "처리 중 오류가 났어요. 잠시 뒤 다시 시도해 주세요."
    try:
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
    except discord.HTTPException:
        pass


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    bot.run(TOKEN, log_handler=None)
