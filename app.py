from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
import sqlite3
import os
from datetime import datetime, timedelta

app = Flask(__name__, static_folder='static')
CORS(app)

DB_PATH = 'barbearia.db'

# ─── Database Setup ───────────────────────────────────────────────────────────

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    cur = conn.cursor()

    cur.executescript('''
        CREATE TABLE IF NOT EXISTS barbeiros (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            nome      TEXT    NOT NULL,
            foto_url  TEXT,
            bio       TEXT,
            ativo     INTEGER DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS servicos (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            nome             TEXT    NOT NULL,
            descricao        TEXT,
            preco            REAL    NOT NULL,
            duracao_minutos  INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS agendamentos (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            cliente_nome    TEXT    NOT NULL,
            cliente_tel     TEXT    NOT NULL,
            barbeiro_id     INTEGER NOT NULL,
            servico_id      INTEGER NOT NULL,
            horario_inicio  TEXT    NOT NULL,   -- ISO-8601: "2025-06-10T09:00"
            horario_fim     TEXT    NOT NULL,
            status          TEXT    DEFAULT 'confirmado',
            criado_em       TEXT    DEFAULT (datetime('now','localtime')),
            FOREIGN KEY (barbeiro_id) REFERENCES barbeiros(id),
            FOREIGN KEY (servico_id)  REFERENCES servicos(id)
        );
    ''')

    # Seed data (only if empty)
    if not cur.execute("SELECT 1 FROM barbeiros LIMIT 1").fetchone():
        cur.executescript('''
            INSERT INTO barbeiros (nome, bio) VALUES
                ('Carlos Navarro', 'Especialista em degradê e barba'),
                ('Rafael Moura',   'Mestre em cortes clássicos e modernos'),
                ('Diego Santos',   'Expert em tranças e penteados afro');

            INSERT INTO servicos (nome, descricao, preco, duracao_minutos) VALUES
                ('Corte Simples',     'Corte tradicional na tesoura ou máquina', 35.00, 30),
                ('Corte + Barba',     'Corte completo com design de barba',       60.00, 60),
                ('Barba Completa',    'Barba com navalha, toalha quente e óleo',  40.00, 30),
                ('Degradê Americano', 'Fade preciso nas laterais',                50.00, 45),
                ('Luzes / Mechas',    'Coloração parcial ou total',               90.00, 90),
                ('Hidratação Capilar','Tratamento com máscara nutritiva',         45.00, 45);
        ''')

    conn.commit()
    conn.close()

# ─── Helpers ──────────────────────────────────────────────────────────────────

def check_conflict(barbeiro_id, inicio_str, fim_str, exclude_id=None):
    """Returns True if there is a scheduling conflict."""
    conn = get_db()
    query = '''
        SELECT id FROM agendamentos
        WHERE barbeiro_id = ?
          AND status != 'cancelado'
          AND horario_inicio < ?
          AND horario_fim   > ?
    '''
    params = [barbeiro_id, fim_str, inicio_str]
    if exclude_id:
        query += ' AND id != ?'
        params.append(exclude_id)

    row = conn.execute(query, params).fetchone()
    conn.close()
    return row is not None

# ─── Routes ───────────────────────────────────────────────────────────────────

@app.route('/')
def index():
    return send_from_directory('static', 'index.html')

@app.route('/manifest.json')
def manifest():
    return send_from_directory('static', 'manifest.json')

@app.route('/sw.js')
def sw():
    return send_from_directory('static', 'sw.js',
                               mimetype='application/javascript')

@app.route('/.well-known/assetlinks.json')
def assetlinks():
    """Required for TWA (Play Store) — Digital Asset Links verification."""
    return send_from_directory('static/.well-known', 'assetlinks.json',
                               mimetype='application/json')

# ── Barbeiros ─────────────────────────────────────────────────────────────────

@app.route('/api/barbeiros', methods=['GET'])
def list_barbeiros():
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM barbeiros WHERE ativo = 1 ORDER BY nome"
    ).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])

# ── Serviços ──────────────────────────────────────────────────────────────────

@app.route('/api/servicos', methods=['GET'])
def list_servicos():
    conn = get_db()
    rows = conn.execute("SELECT * FROM servicos ORDER BY nome").fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])

# ── Horários Disponíveis ──────────────────────────────────────────────────────

@app.route('/api/horarios-disponiveis', methods=['GET'])
def horarios_disponiveis():
    """
    Query params:
      barbeiro_id  – required
      servico_id   – required
      data         – required (YYYY-MM-DD)
    Returns list of available HH:MM slots (09:00 – 19:00, step = duracao).
    """
    barbeiro_id = request.args.get('barbeiro_id', type=int)
    servico_id  = request.args.get('servico_id',  type=int)
    data        = request.args.get('data', '')

    if not all([barbeiro_id, servico_id, data]):
        return jsonify({'erro': 'Parâmetros barbeiro_id, servico_id e data são obrigatórios'}), 400

    conn = get_db()
    servico = conn.execute(
        "SELECT duracao_minutos FROM servicos WHERE id = ?", (servico_id,)
    ).fetchone()
    conn.close()

    if not servico:
        return jsonify({'erro': 'Serviço não encontrado'}), 404

    duracao = servico['duracao_minutos']
    abertura = datetime.strptime(f"{data} 09:00", "%Y-%m-%d %H:%M")
    fechamento = datetime.strptime(f"{data} 19:00", "%Y-%m-%d %H:%M")

    slots = []
    current = abertura
    while current + timedelta(minutes=duracao) <= fechamento:
        fim = current + timedelta(minutes=duracao)
        inicio_str = current.strftime("%Y-%m-%dT%H:%M")
        fim_str    = fim.strftime("%Y-%m-%dT%H:%M")

        if not check_conflict(barbeiro_id, inicio_str, fim_str):
            slots.append(current.strftime("%H:%M"))

        current += timedelta(minutes=30)

    return jsonify({'horarios': slots, 'duracao_minutos': duracao})

# ── Agendamentos ──────────────────────────────────────────────────────────────

@app.route('/api/agendamentos', methods=['GET'])
def list_agendamentos():
    tel = request.args.get('tel', '').strip()
    if not tel:
        return jsonify({'erro': 'Informe o telefone para consultar agendamentos'}), 400

    conn = get_db()
    rows = conn.execute('''
        SELECT a.*, b.nome AS barbeiro_nome, s.nome AS servico_nome,
               s.preco, s.duracao_minutos
        FROM agendamentos a
        JOIN barbeiros b ON b.id = a.barbeiro_id
        JOIN servicos  s ON s.id = a.servico_id
        WHERE a.cliente_tel = ?
          AND a.horario_inicio >= datetime('now','localtime')
        ORDER BY a.horario_inicio
    ''', (tel,)).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@app.route('/api/agendamentos', methods=['POST'])
def create_agendamento():
    data = request.get_json(force=True)

    required = ['cliente_nome', 'cliente_tel', 'barbeiro_id',
                'servico_id', 'data', 'hora']
    for field in required:
        if not data.get(field):
            return jsonify({'erro': f'Campo obrigatório ausente: {field}'}), 400

    conn = get_db()
    servico = conn.execute(
        "SELECT duracao_minutos FROM servicos WHERE id = ?",
        (data['servico_id'],)
    ).fetchone()

    if not servico:
        conn.close()
        return jsonify({'erro': 'Serviço não encontrado'}), 404

    inicio_str = f"{data['data']}T{data['hora']}"
    fim_dt     = datetime.strptime(inicio_str, "%Y-%m-%dT%H:%M") \
                 + timedelta(minutes=servico['duracao_minutos'])
    fim_str    = fim_dt.strftime("%Y-%m-%dT%H:%M")

    if check_conflict(data['barbeiro_id'], inicio_str, fim_str):
        conn.close()
        return jsonify({'erro': 'Horário indisponível. Escolha outro horário.'}), 409

    cur = conn.execute('''
        INSERT INTO agendamentos
            (cliente_nome, cliente_tel, barbeiro_id, servico_id,
             horario_inicio, horario_fim)
        VALUES (?, ?, ?, ?, ?, ?)
    ''', (
        data['cliente_nome'], data['cliente_tel'],
        data['barbeiro_id'],  data['servico_id'],
        inicio_str, fim_str
    ))
    conn.commit()

    novo = conn.execute('''
        SELECT a.*, b.nome AS barbeiro_nome, s.nome AS servico_nome, s.preco
        FROM agendamentos a
        JOIN barbeiros b ON b.id = a.barbeiro_id
        JOIN servicos  s ON s.id = a.servico_id
        WHERE a.id = ?
    ''', (cur.lastrowid,)).fetchone()
    conn.close()

    return jsonify(dict(novo)), 201


@app.route('/api/agendamentos/<int:ag_id>', methods=['DELETE'])
def cancel_agendamento(ag_id):
    tel = request.args.get('tel', '').strip()
    conn = get_db()
    row = conn.execute(
        "SELECT id FROM agendamentos WHERE id = ? AND cliente_tel = ?",
        (ag_id, tel)
    ).fetchone()

    if not row:
        conn.close()
        return jsonify({'erro': 'Agendamento não encontrado ou acesso negado'}), 404

    conn.execute(
        "UPDATE agendamentos SET status = 'cancelado' WHERE id = ?", (ag_id,)
    )
    conn.commit()
    conn.close()
    return jsonify({'mensagem': 'Agendamento cancelado com sucesso'})

# ─────────────────────────────────────────────────────────────────────────────

if __name__ == '__main__':
    init_db()
    print("✂️  Barbearia API running on http://localhost:5000")
    app.run(debug=True, port=5000)

# Added: Digital Asset Links for TWA Play Store verification
# Place after the sw.js route — this is appended at end and works fine

