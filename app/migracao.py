"""Migração no lugar (sem apagar dados): cria tabelas novas, acrescenta colunas que faltam e valores novos de enum."""
import logging

from sqlalchemy import inspect, text

from models import PERFIS_PADRAO, Base, Perfil, Status, engine

log = logging.getLogger("central")


def migrar():
    Base.metadata.create_all(engine)          # só cria o que não existe
    if engine.dialect.name != "postgresql":
        return
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as con:
        for tipo, enum in (("perfil", Perfil), ("status", Status)):
            for v in enum:
                con.execute(text(f"ALTER TYPE {tipo} ADD VALUE IF NOT EXISTS '{v.value}'"))
    insp = inspect(engine)
    with engine.begin() as con:
        for tabela in Base.metadata.sorted_tables:
            existentes = {c["name"] for c in insp.get_columns(tabela.name)}
            for col in tabela.columns:
                if col.name in existentes:
                    continue
                tipo = col.type.compile(dialect=engine.dialect)
                con.execute(text(f'ALTER TABLE {tabela.name} ADD COLUMN IF NOT EXISTS "{col.name}" {tipo}'))
                log.info("migração: %s.%s (%s) criada", tabela.name, col.name, tipo)
        # conversas do WhatsApp: identificador de conta @lid é maior que um telefone
        con.execute(text("ALTER TABLE conversa_wa ALTER COLUMN telefone_e164 TYPE varchar(40)"))
        con.execute(text("ALTER TABLE usuario ALTER COLUMN telefone TYPE varchar(60)"))
        # anexo pode ser de tarefa (antes só de mensagem)
        con.execute(text("ALTER TABLE anexo ALTER COLUMN mensagem_id DROP NOT NULL"))
        # grupos: "menor carga" saiu; padrão é a fila do grupo
        con.execute(text("UPDATE grupo SET modo = 'fila' WHERE modo IS NULL OR modo NOT IN ('fila', 'rodizio')"))
        # tipos de atividade numerados a partir de 1
        if con.execute(text("SELECT count(*) FROM tipo_atividade WHERE ordem = 0")).scalar():
            for i, (tid,) in enumerate(con.execute(text("SELECT id FROM tipo_atividade ORDER BY ordem, id")).fetchall(), start=1):
                con.execute(text("UPDATE tipo_atividade SET ordem = :o WHERE id = :i"), {"o": i, "i": tid})
        # perfis renomeados (27/10/2026): Técnico → Assistente, Coordenador → Analista
        con.execute(text("UPDATE perfil_acesso SET nome = 'Assistente' WHERE nome = 'Técnico'"))
        con.execute(text("UPDATE perfil_acesso SET nome = 'Analista' WHERE nome = 'Coordenador'"))
        # direitos por módulo (estilo GLPI): na primeira vez, cada perfil padrão soma os direitos do seu nome às permissões que já tinha
        if not con.execute(text("SELECT count(*) FROM perfil_acesso WHERE permissoes LIKE '%.%'")).scalar():
            for pid, nome, perms in con.execute(text("SELECT id, nome, coalesce(permissoes, '') FROM perfil_acesso")).fetchall():
                atuais = [x for x in perms.split(",") if x]
                novos = atuais + [x for x in PERFIS_PADRAO.get(nome, []) if x not in atuais and ("." in x or x == "relatorio")]
                if novos != atuais:
                    con.execute(text("UPDATE perfil_acesso SET permissoes = :p WHERE id = :i"), {"p": ",".join(novos), "i": pid})
                    log.info("migração: direitos por módulo no perfil %s", nome)
        # direitos v2 (27/10/2026): um módulo por item de menu + leitura de entidades, ITIL e status para Analista e Assistente
        ver = con.execute(text("SELECT valor FROM config WHERE chave = 'direitos_versao'")).scalar()
        if ver != '{"v": 2}':
            novos_v2 = {"painel_inicio.ler", "visao.ler", "meus.ler", "fila.ler", "lixeira.ler", "lixeira.atualizar", "buscas.ler",
                        "buscas.criar", "buscas.atualizar", "buscas.excluir", "entidades.ler", "categorias.ler", "status.ler", "relatorio"}
            for pid, nome, perms in con.execute(text("SELECT id, nome, coalesce(permissoes, '') FROM perfil_acesso WHERE nome IN ('Analista', 'Assistente')")).fetchall():
                atuais = [x for x in perms.split(",") if x]
                con.execute(text("UPDATE perfil_acesso SET permissoes = :p WHERE id = :i"),
                            {"p": ",".join(atuais + sorted(novos_v2 - set(atuais))), "i": pid})
            con.execute(text("""INSERT INTO config (chave, valor, atualizado_em) VALUES ('direitos_versao', '{"v": 2}', now())
                                ON CONFLICT (chave) DO UPDATE SET valor = EXCLUDED.valor"""))
            log.info("migração: direitos v2 nos perfis Analista e Assistente")
        # login único (padrão GLPI)
        con.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ux_usuario_login ON usuario (lower(login)) WHERE login IS NOT NULL"))
        # perfis antigos → novos
        con.execute(text("UPDATE usuario SET perfil = 'gestor' WHERE perfil::text = 'admin'"))
        con.execute(text("UPDATE usuario SET perfil = 'cliente' WHERE perfil::text = 'solicitante'"))
        # colunas novas com padrão de negócio
        con.execute(text("UPDATE usuario SET ve_empresa = false WHERE ve_empresa IS NULL"))
        con.execute(text("UPDATE categoria SET visivel_cliente = true WHERE visivel_cliente IS NULL"))
        con.execute(text("UPDATE categoria SET ordem = 0 WHERE ordem IS NULL"))
        # categorias da POC (lista plana) saem de cena quando o catálogo ITIL ainda não existe
        tem_itil = con.execute(text("SELECT count(*) FROM categoria WHERE pai_id IS NOT NULL")).scalar()
        if not tem_itil:
            n = con.execute(text("UPDATE categoria SET ativo = false WHERE pai_id IS NULL")).rowcount
            if n:
                log.info("migração: %s categorias antigas desativadas (o catálogo ITIL entra no lugar)", n)
