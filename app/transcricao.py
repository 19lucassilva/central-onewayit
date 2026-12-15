"""Transcrição dos áudios anexados (gravados na Central, vindos por e-mail, WhatsApp encaminhado…) no próprio servidor.

Usa o Whisper (faster-whisper, CPU): nada sai da OneWay IT e não tem custo por minuto. O modelo fica em WHISPER_DIR
(baixado na primeira vez) e só ocupa memória enquanto há áudio na fila: depois de transcrever, é liberado.
Se o acompanhamento ou a tarefa foi lançado só com o áudio, o texto transcrito vira o texto dele
(aparece no chamado, nos relatórios e no CSV das horas)."""
import gc
import logging
import os
import threading

from models import Anexo, Mensagem, SessionLocal, Tarefa

log = logging.getLogger("central")

MODELO = os.environ.get("WHISPER_MODELO", "small")
PASTA = os.environ.get("WHISPER_DIR", "/data/whisper")
LIMITE_MIN = int(os.environ.get("WHISPER_LIMITE_MIN", "20"))   # áudio mais longo que isso não é transcrito
_trava = threading.Lock()


def marcar(a: Anexo):
    """Chamado ao criar o anexo: áudio entra na fila de transcrição."""
    if a.visual == "audio":
        a.transcricao_estado = "pendente"


def _texto(modelo, caminho):
    trechos, info = modelo.transcribe(caminho, language="pt", beam_size=5, vad_filter=True,
                                      initial_prompt="Atendimento de suporte de TI da OneWay IT: chamado, usuário, computador, impressora, rede, e-mail, Outlook.")
    if info.duration and info.duration > LIMITE_MIN * 60:
        return None
    return " ".join(t.text.strip() for t in trechos).strip()


def transcrever_pendentes():
    """Job do agendador (a cada 20 s): transcreve a fila, um áudio por vez."""
    if not _trava.acquire(blocking=False):
        return
    modelo = None
    db = SessionLocal()
    try:
        while True:
            a = db.query(Anexo).filter(Anexo.transcricao_estado == "pendente").order_by(Anexo.id).first()
            if not a:
                break
            try:
                if modelo is None:
                    from faster_whisper import WhisperModel
                    modelo = WhisperModel(MODELO, device="cpu", compute_type="int8", cpu_threads=4, download_root=PASTA)
                texto = _texto(modelo, a.caminho)
                if texto is None:
                    a.transcricao_estado, a.transcricao = "longo", f"Áudio com mais de {LIMITE_MIN} min: não transcrito."
                else:
                    a.transcricao_estado, a.transcricao = "ok", texto or "(sem fala reconhecida)"
                    dono = db.get(Mensagem, a.mensagem_id) if a.mensagem_id else db.get(Tarefa, a.tarefa_id) if a.tarefa_id else None
                    campo = "corpo" if isinstance(dono, Mensagem) else "descricao"
                    if dono is not None and texto and not (getattr(dono, campo) or "").strip():
                        setattr(dono, campo, f"🎙 {texto}")
                log.info("transcrição: anexo %s (%s) %s", a.id, a.nome, a.transcricao_estado)
            except Exception as e:
                log.exception("transcrição do anexo %s: %s", a.id, e)
                a.transcricao_estado, a.transcricao = "erro", "Não foi possível transcrever este áudio."
            db.commit()
    finally:
        db.close()
        if modelo is not None:   # libera a memória do modelo até o próximo áudio
            del modelo; gc.collect()
        _trava.release()
