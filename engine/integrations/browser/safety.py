"""
Safety rules of the browser agent.

  classify_action()   does this click / key press submit, send, buy, pay, book, delete, log in or change an account?
                      Looked at: element type (submit buttons, Enter in a form field), its text / label / name / id
                      (multilingual word lists), the link target, the form action, and the page context (checkout,
                      payment, login, account pages: there any button counts). When in doubt it says yes: the tool
                      then shows the explicit confirmation dialog with the page, the form fields and their values.
  sensitive_field()   password, payment card, IBAN / bank account and one-time-code fields
  sensitive_text()    text that IS a card number (Luhn) or an IBAN (mod 97), whatever the field
  provided_by_user()  such values are typed only when the user wrote them in the message of this turn
  UrlPolicy           http(s) only, per-domain allow/deny list, private/local network addresses blocked unless the
                      owner allows them (browser_agent.allow_private_network); checked for every request of the page.
                      address_problem() applies the same address rules to the address the browser actually connected
                      to (DNS rebinding: a name that pointed to a public address at the check and to a blocked one
                      when Chromium resolved it again; server.rebinding_guard)
  with_web_button()   the WEB button for the browser, a separate program: a user's red button refuses its requests
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from engine.integrations.browser.backend import Element, PageSnapshot

# --------------------------------------------------------------------------- #
# Multilingual word lists (data): English, Italian, French, Spanish, German, Portuguese, Russian, Chinese, Japanese.
# Text is lower-cased before matching. Keep every word and add the equivalents of other languages to the same list.
# --------------------------------------------------------------------------- #

def _words(*items: str) -> re.Pattern:
    """Latin-script words match on word boundaries; CJK words anywhere."""
    parts = []
    for item in items:
        escaped = re.escape(item).replace(r"\ ", r"[\s_-]*")
        parts.append(escaped if re.search(r"[぀-ヿ一-鿿]", item) else rf"(?<![^\W_]){escaped}(?![^\W_])")
    return re.compile("|".join(parts), re.IGNORECASE)


# Order matters: the first matching kind names the confirmation
COMMIT_KINDS: list[tuple[str, re.Pattern]] = [
    ("purchase", _words(
        "buy", "buy now", "purchase", "pay", "pay now", "checkout", "check out", "place order", "order now",
        "complete order", "confirm order", "submit order", "proceed to payment", "proceed to checkout", "donate",
        "subscribe", "add payment", "upgrade", "acquista", "acquista ora", "compra", "compra ora", "paga", "paga ora",
        "procedi al pagamento", "procedi all'acquisto", "vai alla cassa", "conferma ordine", "conferma l'ordine",
        "invia ordine", "ordina", "ordina ora", "abbonati", "dona", "acheter", "payer", "commander", "passer la commande",
        "valider la commande", "valider mon panier", "procéder au paiement", "s'abonner", "faire un don", "comprar",
        "pagar", "realizar pedido", "tramitar pedido", "finalizar compra", "suscribirse", "donar", "kaufen",
        "jetzt kaufen", "bezahlen", "zahlungspflichtig bestellen", "bestellen", "zur kasse", "abonnieren", "spenden",
        "finalizar pedido", "fazer pedido", "assinar agora", "doar", "купить", "оплатить", "оформить заказ", "заказать",
        "подписаться", "пожертвовать", "购买", "立即购买", "支付", "付款", "结算", "提交订单", "下单", "订阅", "捐赠",
        "購入", "今すぐ購入", "支払", "注文", "注文を確定", "レジに進む", "決済", "寄付")),
    ("booking", _words(
        "book", "book now", "reserve", "confirm booking", "confirm reservation", "prenota", "prenota ora",
        "conferma prenotazione", "réserver", "confirmer la réservation", "reservar", "confirmar reserva", "buchen",
        "jetzt buchen", "reservieren", "забронировать", "бронировать", "预订", "预约", "予約", "予約する")),
    ("delete", _words(
        "delete", "remove", "erase", "deactivate", "unsubscribe", "close account", "cancel subscription",
        "cancel order", "empty trash", "elimina", "cancella", "rimuovi", "disattiva", "disiscriviti",
        "annulla abbonamento", "annulla ordine", "chiudi account", "supprimer", "effacer", "retirer", "désactiver",
        "se désabonner", "résilier", "eliminar", "borrar", "quitar", "desactivar", "darse de baja",
        "cancelar suscripción", "löschen", "entfernen", "deaktivieren", "kündigen", "excluir", "apagar", "remover",
        "desativar", "cancelar assinatura", "удалить", "стереть", "отписаться", "деактивировать", "删除", "移除",
        "注销", "取消订阅", "削除", "消去", "退会", "解約", "購読解除")),
    ("login", _words(
        "log in", "login", "sign in", "signin", "sign up", "signup", "register", "create account", "log out", "logout",
        "sign out", "accedi", "entra", "registrati", "iscriviti", "crea account", "esci", "disconnetti",
        "se connecter", "connexion", "s'inscrire", "créer un compte", "se déconnecter", "déconnexion",
        "iniciar sesión", "acceder", "entrar", "registrarse", "crear cuenta", "cerrar sesión", "anmelden",
        "einloggen", "registrieren", "konto erstellen", "abmelden", "ausloggen", "fazer login", "iniciar sessão",
        "cadastrar", "cadastre-se", "registrar", "criar conta", "sair", "войти", "вход", "зарегистрироваться",
        "регистрация", "выйти", "登录", "登入", "注册", "退出", "登出", "ログイン", "サインイン", "新規登録",
        "会員登録", "ログアウト")),
    ("account", _words(
        "change password", "reset password", "update password", "save changes", "update profile", "update account",
        "change email", "save", "confirm", "verify", "apply changes", "cambia password", "reimposta password",
        "salva", "salva modifiche", "aggiorna profilo", "conferma", "verifica", "modifier le mot de passe",
        "enregistrer", "enregistrer les modifications", "confirmer", "valider", "vérifier", "cambiar contraseña",
        "guardar", "guardar cambios", "confirmar", "verificar", "passwort ändern", "speichern",
        "änderungen speichern", "bestätigen", "überprüfen", "alterar senha", "salvar", "salvar alterações",
        "сменить пароль", "сохранить", "сохранить изменения", "подтвердить", "修改密码", "保存", "保存更改", "确认",
        "パスワード変更", "変更を保存", "確認", "確定")),
    ("send", _words(
        "send", "submit", "post", "publish", "reply", "comment", "share", "upload", "apply now", "transfer", "sign",
        "send message", "invia", "inoltra", "pubblica", "rispondi", "commenta", "condividi", "carica", "candidati",
        "trasferisci", "bonifico", "firma", "envoyer", "soumettre", "publier", "répondre", "partager", "téléverser",
        "postuler", "virement", "signer", "enviar", "publicar", "responder", "compartir", "subir", "postularse",
        "transferir", "firmar", "senden", "absenden", "abschicken", "einreichen", "veröffentlichen", "antworten",
        "teilen", "hochladen", "bewerben", "überweisen", "unterschreiben", "submeter", "compartilhar", "carregar",
        "candidatar", "assinar", "отправить", "опубликовать", "ответить", "поделиться", "загрузить", "перевести",
        "подписать", "发送", "提交", "发布", "回复", "分享", "上传", "转账", "签署", "送信", "提出", "投稿", "公開",
        "返信", "共有", "アップロード", "振込", "署名")),
]

COMMIT_KIND_NAMES = {kind for kind, _ in COMMIT_KINDS} | {"submit"}

# Link targets that act by themselves (GET links that log out, delete, unsubscribe, pay...)
ACTING_LINK = re.compile(
    r"log-?out|sign-?out|delete|remove|unsubscribe|deactivate|checkout|/pay\b|/payment|/confirm|/cancel|/order|"
    r"/purchase|/buy\b|/book\b|/reserv|/transfer|elimina|cancella|disiscriv|abmelden|supprim|desuscrib|baja\b",
    re.IGNORECASE)

# Pages where any button may commit something: checkout, payment, login, account, bank (url, title, form action)
SENSITIVE_PAGE = re.compile(
    r"checkout|payment|\bpay\b|/pay/|billing|\bcart\b|basket|/order|\blog-?in\b|sign-?in|sign-?up|/register|"
    r"/account|password|/auth|/oauth|/sso|\bbank|wallet|subscription|/settings|/profile|/delete|"
    r"cassa|pagament|carrello|ordine|accedi|registrazion|banca|paiement|panier|commande|connexion|compte|"
    r"pago|carrito|pedido|cuenta|kasse|zahlung|warenkorb|bestellung|konto|anmeld|pagamento|carrinho|conta|"
    r"оплат|корзин|заказ|вход|аккаунт|支付|结算|购物车|订单|登录|账户|決済|カート|注文|ログイン|アカウント",
    re.IGNORECASE)

KIND_PASSWORD, KIND_CARD, KIND_IBAN, KIND_OTP = "password", "payment card", "IBAN / bank account", "one-time code"

PASSWORD_HINTS = re.compile(
    r"passw|passwort|kennwort|mot[\s_-]*de[\s_-]*passe|contraseña|contrasena|senha|пароль|密码|パスワード|"
    r"parola[\s_-]*d'ordine|\bpin\b|passcode|passphrase", re.IGNORECASE)
CARD_HINTS = re.compile(
    r"card[\s_-]*(number|no\b|num)|cardnumber|cc[\s_-]*(num|number|csc|cvc|exp)|credit[\s_-]*card|debit[\s_-]*card|"
    r"\bcvv|\bcvc|\bcsc\b|\bcvv2\b|security[\s_-]*code|expir|numero[\s_-]*(della[\s_-]*)?carta|carta[\s_-]*di[\s_-]*credito|"
    r"codice[\s_-]*di[\s_-]*sicurezza|scadenza|carte[\s_-]*bancaire|num[ée]ro[\s_-]*de[\s_-]*carte|cryptogramme|"
    r"tarjeta|kreditkarte|kartennummer|prüfnummer|cart[ãa]o|номер[\s_-]*карты|кредитн|卡号|信用卡|银行卡|安全码|"
    r"カード番号|クレジットカード|セキュリティコード|有効期限", re.IGNORECASE)
IBAN_HINTS = re.compile(
    r"\biban\b|\bbic\b|\bswift\b|account[\s_-]*number|routing[\s_-]*number|sort[\s_-]*code|conto[\s_-]*corrente|"
    r"num[ée]ro[\s_-]*de[\s_-]*compte|cuenta[\s_-]*bancaria|kontonummer|n[úu]mero[\s_-]*da[\s_-]*conta|"
    r"расч[её]тный[\s_-]*сч[её]т|номер[\s_-]*сч[её]та|银行账号|口座番号", re.IGNORECASE)
OTP_HINTS = re.compile(
    r"\botp\b|one[\s_-]*time|verification[\s_-]*code|auth(entication)?[\s_-]*code|\b2fa\b|two[\s_-]*factor|"
    r"sms[\s_-]*code|codice[\s_-]*(otp|di[\s_-]*verifica|sms)|code[\s_-]*de[\s_-]*(vérification|confirmation)|"
    r"código[\s_-]*de[\s_-]*(verificación|confirmación|verificação)|bestätigungscode|einmalcode|"
    r"код[\s_-]*(подтверждения|из[\s_-]*смс)|一次性|验证码|認証コード|確認コード|ワンタイム", re.IGNORECASE)
SENSITIVE_AUTOCOMPLETE = {
    "current-password": KIND_PASSWORD, "new-password": KIND_PASSWORD, "one-time-code": KIND_OTP,
    "cc-number": KIND_CARD, "cc-csc": KIND_CARD, "cc-exp": KIND_CARD, "cc-exp-month": KIND_CARD,
    "cc-exp-year": KIND_CARD, "cc-type": KIND_CARD,
}
LOGOUT_WORDS = re.compile(r"out\b|esci|disconnet|déconnex|cerrar|abmelden|ausloggen|\bsair\b|выйти|退出|登出|ログアウト",
                          re.IGNORECASE)
SEARCH_WORDS = _words("search", "find", "filter", "go", "cerca", "trova", "filtra", "rechercher", "chercher", "filtrer",
                      "buscar", "filtrar", "suchen", "finden", "filtern", "pesquisar", "procurar", "поиск", "найти",
                      "搜索", "查找", "検索")
ENTER_KEYS = {"enter", "return", "numpadenter", "kp_enter"}


@dataclass
class CommitCheck:
    kind: str                  # purchase | booking | delete | login | account | send | submit
    reason: str                # plain English for the logs and the model
    element: Element | None = None


def _element_text(element: Element) -> str:
    return " ".join(part for part in (element.name, element.label, element.value if element.kind == "button" else "",
                                      element.field_name, element.placeholder) if part)


def _kind_of_words(text: str) -> str | None:
    for kind, pattern in COMMIT_KINDS:
        if text and pattern.search(text):
            return kind
    return None


def commit_words(text: str) -> str | None:
    """The kind of commitment a button's text names (purchase, booking, delete, login, account, send, submit) or None;
    also used for the desktop's accessible elements (engine/tools/desktop/accessibility.py)."""
    return _kind_of_words(text)


def is_sensitive_page(snapshot: PageSnapshot | None, element: Element | None = None) -> bool:
    if snapshot is None:
        return False
    context = f"{snapshot.url} {snapshot.title}"
    if element is not None and element.form_action:
        context += f" {element.form_action}"
    if SENSITIVE_PAGE.search(context):
        return True
    # A form holding a password field is a login / account form
    if element is not None and element.form:
        return any(sensitive_field(other) == KIND_PASSWORD for other in snapshot.form_elements(element.form))
    return False


def _is_button(element: Element) -> bool:
    return element.kind == "button" or element.role in ("button", "menuitem", "switch") or (
        element.tag == "input" and element.type in ("submit", "image"))


def _submits_form(element: Element) -> bool:
    """A button that submits its form: <button> without type (the default is submit) or type=submit, input submit/image."""
    if not element.form:
        return False
    if element.tag == "button":
        return element.type in ("", "submit")
    return element.tag == "input" and element.type in ("submit", "image")


def classify_click(element: Element, snapshot: PageSnapshot | None) -> CommitCheck | None:
    if element.kind in ("checkbox", "radio", "select", "textbox", "password", "range", "date", "color", "file"):
        return None
    text = _element_text(element)
    kind = _kind_of_words(text)
    if element.commit:                             # flagged by the extension of the user's browser on the live page
        flagged = element.commit if element.commit in COMMIT_KIND_NAMES else "submit"
        return CommitCheck(kind or flagged, f"the browser extension flags '{element.display_name}' as {flagged}", element)
    if element.kind == "link" and not _is_button(element):
        # Links only navigate, except the ones that act by themselves (buy, delete, book, log out...)
        if kind in ("purchase", "delete", "booking") or (kind == "login" and LOGOUT_WORDS.search(text)):
            return CommitCheck(kind, f"link '{element.display_name}' looks like a {kind} action", element)
        target = urlsplit(element.href or "")
        if element.href and ACTING_LINK.search(f"{target.path}?{target.query}"):
            return CommitCheck(kind or "submit", f"link target {element.href[:120]} acts by itself", element)
        return None
    if kind:
        return CommitCheck(kind, f"'{element.display_name or element.field_name}' looks like a {kind} action", element)
    if _submits_form(element) and _is_search_form(element, snapshot):
        return None                                # a search / filter (GET, search field, no sensitive field)
    if _submits_form(element):
        form_kind = _form_kind(element, snapshot)
        return CommitCheck(form_kind or "submit", "this button submits a form", element)
    if _is_button(element) and is_sensitive_page(snapshot, element):
        return CommitCheck("submit", "button on a checkout / payment / login / account page", element)
    return None


def _is_search_form(element: Element, snapshot: PageSnapshot | None) -> bool:
    """A GET form that only searches or filters, outside sensitive pages and without sensitive fields."""
    if element.form_method not in ("", "get") or snapshot is None or is_sensitive_page(snapshot, element):
        return False
    fields = snapshot.form_elements(element.form)
    if any(sensitive_field(other) for other in fields):
        return False
    if SEARCH_WORDS.search(_element_text(element)):
        return True
    return any(other.type == "search" or other.role in ("search", "searchbox")
               or other.field_name.lower() in ("q", "query", "search", "s", "k", "keyword", "keywords", "term")
               for other in fields)


def _form_kind(element: Element, snapshot: PageSnapshot | None) -> str | None:
    """Kind of a form from its action, its submit buttons and its fields (a password field = login)."""
    if element.form_action:
        kind = _kind_of_words(urlsplit(element.form_action).path.replace("/", " ").replace("-", " "))
        if kind:
            return kind
    if snapshot is not None and element.form:
        fields = snapshot.form_elements(element.form)
        for other in fields:
            if _submits_form(other):
                kind = _kind_of_words(_element_text(other))
                if kind:
                    return kind
        if any(sensitive_field(other) == KIND_PASSWORD for other in fields):
            return "login"
        if any(sensitive_field(other) in (KIND_CARD, KIND_IBAN) for other in fields):
            return "purchase"
    return None


def classify_action(action: str, snapshot: PageSnapshot | None, ref: str | None = None,
                    key: str = "") -> CommitCheck | None:
    """
    None when the action cannot commit anything; otherwise what it would commit. Unknown element on a page with forms
    or on a sensitive page: treated as committing (when in doubt, ask).
    """
    element = snapshot.element(ref) if snapshot is not None and ref else None
    if action == "click":
        if element is None:
            return CommitCheck("submit", "element not in the latest snapshot") if _doubtful(snapshot) else None
        return classify_click(element, snapshot)
    if action == "press":
        last = key.strip().lower().replace(" ", "").split("+")[-1] if key.strip() else ""
        if last not in ENTER_KEYS and last not in ("space", "spacebar") and key != " ":
            return None                            # Tab, arrows, Escape, letters...: nothing is submitted
        if element is None:
            return CommitCheck("submit", "key press with no element given on a page with forms") if _doubtful(snapshot) else None
        if element.tag == "textarea" or element.kind in ("select", "checkbox", "radio"):
            return None                            # Enter in a text area writes a new line
        if element.tag == "input" and element.kind not in ("button",):
            if last not in ENTER_KEYS or not element.form:
                return None
            if _is_search_form(element, snapshot):
                return None
            return CommitCheck(_form_kind(element, snapshot) or "submit", "Enter in a form field submits the form", element)
        return classify_click(element, snapshot)
    return None


def _doubtful(snapshot: PageSnapshot | None) -> bool:
    return snapshot is None or bool(snapshot.forms) or is_sensitive_page(snapshot)


# --------------------------------------------------------------------------- #
# Sensitive fields and values
# --------------------------------------------------------------------------- #

def sensitive_field(element: Element | None) -> str | None:
    if element is None:
        return None
    if element.type == "password":
        return KIND_PASSWORD
    for token in element.autocomplete.lower().split():
        if token in SENSITIVE_AUTOCOMPLETE:
            return SENSITIVE_AUTOCOMPLETE[token]
    text = " ".join((element.label, element.name, element.placeholder, element.field_name, element.autocomplete))
    if OTP_HINTS.search(text):
        return KIND_OTP
    if CARD_HINTS.search(text):
        return KIND_CARD
    if IBAN_HINTS.search(text):
        return KIND_IBAN
    if PASSWORD_HINTS.search(text):
        return KIND_PASSWORD
    return None


def _luhn(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2 == 1:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
    return total % 10 == 0


def _iban_ok(text: str) -> bool:
    rearranged = text[4:] + text[:4]
    try:
        return int("".join(str(int(char, 36)) for char in rearranged)) % 97 == 1
    except ValueError:
        return False


def sensitive_text(text: str) -> str | None:
    compact = re.sub(r"[\s.-]", "", text or "")
    if re.fullmatch(r"\d{13,19}", compact) and _luhn(compact):
        return KIND_CARD
    upper = compact.upper()
    if re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", upper) and _iban_ok(upper):
        return KIND_IBAN
    return None


def provided_by_user(text: str, user_texts: list[str]) -> bool:
    """The exact value is written in the user's own message(s) of this turn (spaces / dashes ignored for numbers)."""
    value = (text or "").strip()
    if not value:
        return False
    compact = re.sub(r"[\s.-]", "", value)
    for source in user_texts:
        if not source:
            continue
        if value in source:
            return True
        if len(compact) >= 4 and compact in re.sub(r"[\s.-]", "", source):
            return True
    return False


# --------------------------------------------------------------------------- #
# Addresses: scheme, allow/deny list, private network
# --------------------------------------------------------------------------- #

def host_of(url: str) -> str:
    host = (urlsplit(url or "").hostname or "").lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host


def domain_matches(host: str, pattern: str) -> bool:
    pattern = pattern.strip().lower().lstrip("*").lstrip(".").rstrip(".")
    if pattern.startswith("www."):
        pattern = pattern[4:]
    host = host.lower().rstrip(".")
    return bool(pattern) and (host == pattern or host.endswith("." + pattern))


# The answer for a host is kept this long (its addresses can change); a lookup that failed is never kept
ADDRESS_CACHE_S = 300.0
MAX_CACHED_ADDRESSES = 2000
UNREACHABLE = "address not reachable: "


def _public(address) -> bool:
    return address.is_global and not (address.is_private or address.is_loopback or address.is_link_local
                                      or address.is_multicast or address.is_reserved or address.is_unspecified)


class UrlPolicy:
    """Checks every address the browser asks for. check() returns the reason for a refusal, or None."""

    def __init__(self, allowed_domains: list[str] | None = None, blocked_domains: list[str] | None = None,
                 allow_private_network: bool = False, resolver=None):
        self.allowed = [d for d in (allowed_domains or []) if isinstance(d, str) and d.strip()]
        self.blocked = [d for d in (blocked_domains or []) if isinstance(d, str) and d.strip()]
        self.allow_private_network = bool(allow_private_network)
        self._resolver = resolver
        self._cache: dict[tuple[str, int], tuple[float, str | None]] = {}     # (host, port) -> (time, refusal)

    @classmethod
    def from_settings(cls, settings) -> "UrlPolicy":
        config = getattr(settings, "browser_agent", None)
        return cls(getattr(config, "allowed_domains", None), getattr(config, "blocked_domains", None),
                   getattr(config, "allow_private_network", False))

    def domain_problem(self, url: str) -> str | None:
        try:
            parts = urlsplit(url or "")
            parts.port                               # noqa: B018 - raises on a port out of range ("host:99999")
        except ValueError:
            return "not a valid web address"
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return "only http(s) web addresses can be opened"
        host = parts.hostname.lower().rstrip(".")
        if any(domain_matches(host, pattern) for pattern in self.blocked):
            return f"{host} is in the blocked sites of the browser agent (Settings: browser_agent.blocked_domains)"
        if self.allowed and not any(domain_matches(host, pattern) for pattern in self.allowed):
            return f"{host} is not in the allowed sites of the browser agent (browser_agent.allowed_domains)"
        return None

    async def _addresses(self, host: str, port: int) -> list[str]:
        if self._resolver is not None:
            return list(await self._resolver(host, port))
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
        return [info[4][0] for info in infos]

    async def check(self, url: str) -> str | None:
        problem = self.domain_problem(url)
        if problem:
            return problem
        parts = urlsplit(url)
        host = parts.hostname.lower().rstrip(".")
        try:
            port = parts.port or (443 if parts.scheme == "https" else 80)
        except ValueError:                                  # a non-numeric port
            return "not a valid address"
        key = (host, port)
        now = time.monotonic()
        cached = self._cache.get(key)
        if cached is not None and now - cached[0] < ADDRESS_CACHE_S:
            return cached[1]
        problem = await (self._owner_network_problem(host, port) if self.allow_private_network
                         else self._network_problem(host, port))
        if not (problem or "").startswith(UNREACHABLE):     # a failed lookup is asked again at the next request
            self._cache.pop(key, None)
            self._cache[key] = (now, problem)
            if len(self._cache) > MAX_CACHED_ADDRESSES:
                self._cache.pop(next(iter(self._cache)))
        return problem

    async def address_problem(self, address: str, port: int) -> str | None:
        """The address rules for the address a response was served from (never cached: it is already resolved)."""
        try:
            literal = ipaddress.ip_address(str(address).strip("[]").split("%")[0])
        except ValueError:
            return None                                     # nothing to check (Playwright gave no usable address)
        host = str(literal)
        problem = await (self._owner_network_problem(host, int(port or 0)) if self.allow_private_network
                         else self._network_problem(host, int(port or 0)))
        return None if (problem or "").startswith(UNREACHABLE) else problem

    async def _owner_network_problem(self, host: str, port: int) -> str | None:
        """
        The home network is allowed (browser_agent.allow_private_network), as for the owner's web tools: never
        CarlEgid's own engine / interface ports on this computer (a page driven from this computer would act with the
        owner's powers) nor link-local addresses (cloud metadata services); engine/security/guards/url_guard.py.
        """
        from engine.security.guards.url_guard import url_problem

        literal = host if ":" not in host else f"[{host}]"
        problem = await url_problem(f"http://{literal}:{port}/", allow_private=True, resolver=self._resolver)
        if problem and problem.startswith("address not reachable"):
            return f"{UNREACHABLE}{host}"                   # asked again at the next request (not cached)
        return problem

    async def _network_problem(self, host: str, port: int) -> str | None:
        try:
            literal = ipaddress.ip_address(host.strip("[]"))
            addresses = [str(literal)]
        except ValueError:
            if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".lan", ".home.arpa")):
                return f"{host} is a local network address (allowed only when the owner enables browser_agent.allow_private_network)"
            try:
                addresses = await self._addresses(host, port)
            except OSError:
                return f"{UNREACHABLE}{host}"
        for text in addresses:
            try:
                address = ipaddress.ip_address(text.split("%")[0])
            except ValueError:
                return f"unexpected address for {host}"
            if not _public(address):
                return (f"{host} points to a private / local network address (allowed only when the owner enables "
                        "browser_agent.allow_private_network)")
        return None


WEB_BUTTON_REFUSAL = ("{host} not reached: it is on the Internet, and the user has blocked CarlEgid's Internet access "
                      "with the WEB button (red). Not an error: tell the user this needs the Internet and that pressing "
                      "the red WEB button unblocks it.")


def with_web_button(check, user_id: str | None):
    """
    A browser's request filter that also keeps the WEB button (engine/core/platform/net_block.py): while this user keeps
    it red, no request of the page reaches the Internet (this computer and the home network stay as the rules say). The
    browser is another program, out of the socket guard's reach, so its requests are asked here, each one, live.
    """
    from engine.core.platform import net_activity, net_attempts, net_block

    async def guarded(url: str) -> str | None:
        if net_block.blocked_for(user_id):
            host = (urlsplit(url).hostname or "") if "://" in url else ""
            if not net_activity.is_local(host):
                net_attempts.record("page", user=net_block.user_key(user_id), host=host, url=url[:2000],
                                    detail="the built-in browser was asked to open this address",
                                    stopped="refused by the WEB button: the page was not opened")
                return WEB_BUTTON_REFUSAL.format(host=host or url[:80])
        return await check(url)
    return guarded
