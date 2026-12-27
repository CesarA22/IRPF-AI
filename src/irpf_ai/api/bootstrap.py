"""O primeiro admin, criado na subida a partir de APP_USER/APP_PASSWORD, e a entrega a ele das
conversas de antes das contas (#201, ADR 0015)."""

from pydantic import SecretStr

from irpf_ai.core.config import Settings
from irpf_ai.core.logging import get_logger
from irpf_ai.core.security import login_canonico
from irpf_ai.core.senha import (
    SenhaMalformadaError,
    SenhaRecusadaError,
    conferir_politica,
    gerar_hash_async,
)
from irpf_ai.db.contas import ContaStore

log = get_logger(__name__)


async def bootstrap_admin(contas: ContaStore, settings: Settings) -> str:
    """Sem nenhum admin ativo, cria o admin ou reativa a conta APP_USER como admin (a porta de
    emergência de quem controla as variáveis). A APP_PASSWORD vale só na criação; fora da
    política, sai um WARNING. De melhor esforço: o Postgres fora do ar não derruba a subida. O log
    nunca leva o login, a senha nem o hash."""
    try:
        resultado = await _bootstrap(contas, settings)
    except Exception:
        log.exception("bootstrap_admin_falhou")
        return "falhou"
    registrar = (
        log.info if resultado in ("criado", "ja_ha_admin", "sem_credenciais") else log.warning
    )
    registrar("bootstrap_admin", resultado=resultado)
    return resultado


async def _bootstrap(contas: ContaStore, settings: Settings) -> str:
    login = login_canonico(settings.app_user) if settings.app_user is not None else None
    if login is None or settings.app_user is None or settings.app_password is None:
        return "sem_credenciais"
    resultado = await _garantir_admin(contas, login, settings.app_user, settings.app_password)
    adocao = await contas.adotar_conversas(login)
    if adocao.adotadas:
        log.info("conversas_sem_dono_adotadas", total=adocao.adotadas)
    if adocao.pendentes:  # invisíveis para todos até a conta APP_USER ser admin ativo
        log.warning("conversas_sem_dono_pendentes", total=adocao.pendentes)
    return resultado


async def _garantir_admin(
    contas: ContaStore, login: str, nome: str, app_password: SecretStr
) -> str:
    if await contas.ha_admin_ativo():
        return "ja_ha_admin"
    senha_hash = None
    if await contas.por_login(login) is None:
        senha = app_password.get_secret_value()
        try:
            conferir_politica(senha, usuario=login, nome=nome)
        except SenhaRecusadaError as erro:
            log.warning("bootstrap_senha_fora_da_politica", codigo=erro.codigo)
        except SenhaMalformadaError:
            return "senha_malformada"
        senha_hash = await gerar_hash_async(senha)
    return await contas.garantir_admin(login=login, nome=nome, senha_hash=senha_hash)
