"""Importa os usuários do GLPI (export JSONL de glpi_users) para a Central: a equipe OneWay IT e os contatos dos clientes.

Uso (dentro do container):  python importar_glpi.py /tmp/usuarios-glpi.jsonl
- Equipe (@onewayit.com.br, Super-Admin/Técnico no GLPI) → Gestor, com os nomes de NOMES_EQUIPE.
- Clientes por domínio do e-mail → empresa (criada se não existir, com o domínio para vincular e-mails novos).
  Perfil "Técnico" do GLPI em conta de cliente vira "Cliente responsável" (vê os chamados da empresa).
- Senha: o hash bcrypt do GLPI ($2y$) vale na Central; sem senha no GLPI, a pessoa usa "Esqueci a senha".
- Contas de sistema, de teste e de domínio pessoal ficam de fora. Pode rodar de novo: atualiza pelo e-mail.
"""
import json, os, sys, uuid

import services as S
from models import Empresa, PerfilAcesso, Perfil, SessionLocal, Usuario, nome_pessoa

EMPRESAS = {"onewayit.com.br": "OneWay IT", "lsmetais.com.br": "LS Metais"}
NOMES_EQUIPE = {"lucas@onewayit.com.br": "Lucas Silva", "elcio@onewayit.com.br": "Élcio Peixotto",
                "gabriel@onewayit.com.br": "Gabriel Silva", "felipe@onewayit.com.br": "Felipe Bitarães"}
IGNORAR_LOGIN = {"glpi", "glpi-system", "Plugin_GLPI_Inventory", "teste", "teste2", "felipe.bitaraes.teste", "via3", "cleitin"}
PREFERIR = {"administrativo.filial@lsmetais.com.br": "keila.arruda"}   # e-mail repetido no GLPI: fica esta conta


def main(arq):
    linhas = [json.loads(l) for l in open(arq, encoding="utf-8") if l.strip()]
    db = SessionLocal()
    pf = {p.nome: p for p in db.query(PerfilAcesso)}
    feitos, pulados = [], []
    try:
        for g in linhas:
            email = (g.get("email") or "").strip().lower()
            dom = email.split("@")[-1] if "@" in email else ""
            if g["login"] in IGNORAR_LOGIN or dom not in EMPRESAS or not g.get("ativo"):
                pulados.append(f"{g['login']} ({email or 'sem e-mail'})"); continue
            if email in PREFERIR and g["login"] != PREFERIR[email]:
                pulados.append(f"{g['login']} (e-mail repetido de {PREFERIR[email]})"); continue
            emp = db.query(Empresa).filter(Empresa.nome == EMPRESAS[dom]).first()
            if not emp:
                emp = Empresa(nome=EMPRESAS[dom], dominios=dom); db.add(emp); db.flush()
            elif dom not in (emp.dominios or ""):
                emp.dominios = ",".join(x for x in [(emp.dominios or "").strip(","), dom] if x)
            perfis = set((g.get("perfis") or "").split(","))
            equipe = dom == "onewayit.com.br"
            nome = NOMES_EQUIPE.get(email) or nome_pessoa(g.get("nome") or "") or g["login"]
            u = db.query(Usuario).filter(Usuario.email == email).first()
            novo = u is None
            if novo:
                u = Usuario(email=email, senha_hash=S.hash_senha(uuid.uuid4().hex)); db.add(u)
            senha = g.get("senha") or ""
            if senha.startswith("$2"):   # mesma senha do GLPI (inclusive a equipe OneWay)
                u.senha_hash = senha
            u.nome, u.login, u.empresa_id, u.glpi_id, u.ativo = nome[:120], g["login"], emp.id, g["glpi_id"], True
            if g.get("tel") and not u.telefone: u.telefone = g["tel"]
            if equipe:
                u.perfil, u.ve_empresa, alvo = Perfil.gestor, False, "Gestor"
            else:
                resp = "Técnico" in perfis or "Super-Admin" in perfis
                u.perfil, u.ve_empresa, alvo = Perfil.cliente, resp, ("Cliente responsável" if resp else "Cliente")
            if pf.get(alvo):
                u.perfis = [pf[alvo]]
            db.flush()
            feitos.append(f"{'novo ' if novo else 'atual'} · {alvo:20} · {emp.nome:10} · {u.nome} <{email}>"
                          + (" · senha do GLPI" if senha.startswith("$2") else ""))
        db.commit()
    finally:
        db.close()
    print("\n".join(feitos)); print(f"\n{len(feitos)} importados · {len(pulados)} fora: " + ", ".join(pulados))


if __name__ == "__main__":
    main(sys.argv[1])
