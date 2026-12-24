import time

import pytest

from ..logic import build_request
from ..masking import sql_secret_spans

SECRET = "Trov" + "ao#9182x"  # montada, para não parecer real a um varredor

WITH_SECRET = [
    "CREATE USER ana WITH PASSWORD '{}'",
    "ALTER ROLE ana PASSWORD '{}' VALID UNTIL '2027-01-01'",
    "CREATE LOGIN ana WITH PASSWORD = N'{}'",
    "CREATE USER 'ana'@'%' IDENTIFIED BY '{}'",
    "ALTER USER ana IDENTIFIED WITH mysql_native_password BY '{}'",
    'CREATE USER ana IDENTIFIED BY "{}"',
    "SET PASSWORD FOR ana = PASSWORD('{}')",
    "UPDATE u SET senha = '{}' WHERE id = 1",
    "UPDATE u SET senha_hash = crypt('{}', gen_salt('bf'))",
    "UPDATE u SET \"api_key\" = '{}'",
    "SELECT 1 FROM u WHERE senha LIKE '{}'",
    "SELECT 1 FROM u WHERE u.password <> '{}'",
    "SELECT 1 FROM u WHERE token IN ('{}')",
    "INSERT INTO u (nome, senha) VALUES ('ana', '{}')",
    "INSERT INTO u (senha, nome) VALUES ('x''y', 'a'), (upper('{}'), 'b')",
    "insert into u(id, dt, [Password]) values (1, now(), N'{}');",
    "SELECT dblink('postgres://ana:{}@servidor/banco')",
    "UPDATE u SET senha = '{}",
]


@pytest.mark.parametrize("template", WITH_SECRET)
@pytest.mark.parametrize("kind", ["sql", "auto"])
def test_password_in_a_literal_does_not_leave(template, kind):
    request = build_request(template.format(SECRET), kind, context=template.format(SECRET))
    assert SECRET not in request.sending().text
    assert request.protected[0].restore(request.protected[0].text) == template.format(SECRET)


@pytest.mark.parametrize(
    "text",
    [
        "SELECT nome FROM u WHERE cidade = 'Recife'",
        "INSERT INTO u (nome, cidade) VALUES ('ana', 'Recife')",
        "SELECT senha FROM u WHERE nome = 'ana'",
        "SELECT senha, 'fixo' FROM u",
        "UPDATE u SET senha = :senha WHERE nome = 'ana'",
        "SELECT '10:30' AS hora",
    ],
)
def test_common_literals_are_sent_as_they_are(text):
    assert sql_secret_spans(text) == []


@pytest.mark.parametrize(
    "piece",
    ["senha", "senha=(", "senha ='", "'", "''", "\\'", "://a:", "insert into a(senha) values (",
     "identified by ", "a_", "_", "password password ", "senha=f(f(f("],
)  # fmt: skip
def test_hostile_text_is_quick(piece):
    start = time.perf_counter()
    sql_secret_spans(piece * (20_000 // len(piece)))
    assert time.perf_counter() - start < 2
