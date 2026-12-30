"""Statement that the configured deep-learning (DL) step did not run (#2553).

The engine records one reason code per session, so a report generated later still
says it. Each text gives the reason and what to do: ``(English, pt-BR)``.
"""

from __future__ import annotations

from typing import Any

DL_NOT_RUN_FIELD = "Deep learning step"

_NOT_AVAILABLE = (
    "The step was not available. See the scan log.",
    "A etapa não estava disponível. Veja o log do scan.",
)

DL_NOT_RUN_TEXTS: dict[str, tuple[str, str]] = {
    "model_unavailable": (
        "The model is not in the local cache. Put it there, or set "
        "DATA_BOAR_DL_ALLOW_DOWNLOAD=1 to allow the download, and scan again.",
        "O modelo não está no cache local. Coloque-o lá, ou defina "
        "DATA_BOAR_DL_ALLOW_DOWNLOAD=1 para permitir o download, e refaça o scan.",
    ),
    "package_missing": (
        "The optional DL packages are not installed. Install the 'dl' extra and scan "
        "again.",
        "Os pacotes opcionais de DL não estão instalados. Instale o extra 'dl' e "
        "refaça o scan.",
    ),
    "cpu_unsupported": (
        "This CPU lacks instructions that the DL packages need. Scan from a newer "
        "machine.",
        "Esta CPU não tem instruções que os pacotes de DL exigem. Faça o scan em uma "
        "máquina mais nova.",
    ),
    "training_failed": (
        "The configured terms could not train the classifier. Give both sensitive and "
        "non_sensitive terms and scan again.",
        "Os termos configurados não permitiram treinar o classificador. Informe termos "
        "sensitive e non_sensitive e refaça o scan.",
    ),
    "terms_file_missing": (
        "The file named in dl_patterns_file was not found. Fix the setting and scan "
        "again.",
        "O arquivo indicado em dl_patterns_file não foi encontrado. Corrija a "
        "configuração e refaça o scan.",
    ),
}


def dl_not_run_reason(db_manager: Any, session_id: str) -> str | None:
    """Reason code recorded for the session, or None (DL ran or was not requested)."""
    if not hasattr(db_manager, "get_dl_not_run_reason"):
        return None
    return db_manager.get_dl_not_run_reason(session_id)


def dl_not_run_text(reason: str) -> str:
    text = DL_NOT_RUN_TEXTS.get(reason, _NOT_AVAILABLE)[0]
    return f"DID NOT RUN. Findings come from the other steps only. {text}"


def dl_not_run_text_pt(reason: str) -> str:
    return DL_NOT_RUN_TEXTS.get(reason, _NOT_AVAILABLE)[1]
