"""PoC DIRPF: agentes de IA sobre grafo de conhecimento para verificação de IRPF."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("irpf-ai")
except PackageNotFoundError:  # pragma: no cover - só fora de um ambiente instalado
    __version__ = "0.0.0"
