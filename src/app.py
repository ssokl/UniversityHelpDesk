"""UniversityHelpDesk — локальная учебная версия, только синтетические данные."""
from pathlib import Path
import os
import sqlite3
import secrets
from contextlib import closing
from flask import Flask, abort, redirect, render_template, request, session, send_file
from werkzeug.security import generate_password_hash, check_password_hash
from docx import Document
from io import BytesIO

ROOT = Path(__file__).resolve().parent
app = Flask(__name__)
app.config.update(SECRET_KEY=secrets.token_bytes(32), SESSION_COOKIE_SAMESITE='Strict',
                  MAX_CONTENT_LENGTH=64_000, DATABASE=ROOT / 'local.sqlite3')
QUESTIONS = {
    'Загрузка файла': ['Название задания', 'Формат файла', 'Размер файла'],
    'Доступ к курсу': ['Название курса', 'Группа', 'Когда курс был виден'],
    'Видеозанятие': ['Название занятия', 'Время занятия', 'Браузер']
}
ROLES = {'student':'Студент', 'support':'Специалист', 'admin':'Администратор'}
ACTIONS = {
 ('support','Новая'):{'Принять':'В работе'},
 ('support','В работе'):{'Уточнить':'Ждёт ответа', 'Предложить решение':'Решена'},
 ('student','Ждёт ответа'):{'Ответить':'В работе'},
 ('student','Решена'):{'Вернуть':'В работе','Подтвердить':'Закрыта'}
}

def missing(category, data):
    return [q for q in QUESTIONS[category] if not data.get(q,'').strip()]

def connect():
    db=sqlite3.connect(app.config['DATABASE'])
    db.row_factory=sqlite3.Row
    db.execute('pragma foreign_keys=on')
    return db

def init(passwords):
    with closing(connect()) as db, db:
        db.executescript("""
        create table if not exists users(login text primary key, role text, hash text);
        create table if not exists categories(name text primary key, active integer default 1);
        create table if not exists tickets(id integer primary key, owner text references users,
            category text references categories, body text, state text, created text default current_timestamp);
        create table if not exists events(id integer primary key, ticket integer references tickets,
            author text references users, state text, note text, stamp text default current_timestamp);
        """)
        for role, password in passwords.items():
            db.execute("insert or ignore into users values (?,?,?)",
                       (role,role,generate_password_hash(password)))
        db.executemany("insert or ignore into categories(name) values (?)",[(q,) for q in QUESTIONS])

@app.before_request
def guard():
    if 'token' not in session:
        session['token']=secrets.token_hex(24)
    if request.method=='POST' and session['token']!=request.form.get('token'):
        abort(400)

@app.route('/',methods=['GET','POST'])
def home():
    user=session.get('user')
    with closing(connect()) as db, db:
        def page(**kwargs):
            return render_template('index.html', roles=ROLES, user=user, **kwargs)
        if not user:
            if request.method=='POST':
                row=db.execute('select * from users where login=?',(request.form.get('login'),)).fetchone()
                if row and check_password_hash(row['hash'],request.form.get('password','')):
                    session.clear()
                    session['user']=row['login']
                    return redirect('/')
                return page(error='Проверьте логин и пароль')
            return page()
        role=db.execute('select role from users where login=?',(user,)).fetchone()[0]
        if request.method=='POST' and request.form.get('act')=='Выход':
            session.clear()
            return redirect('/')
        categories=dict(db.execute('select name,active from categories'))
        active={k:v for k,v in QUESTIONS.items() if categories[k]}
        if request.method=='POST':
            op=request.form['act']
            cat=request.form.get('category')
            if op=='Изменить':
                if role!='admin' or cat not in categories:
                    abort(403)
                db.execute('update categories set active=1-active where name=?',(cat,))
                return redirect('/')
            if op=='Отправить':
                if role!='student' or cat not in active:
                    abort(403)
                desc=request.form['desc'].strip()
                if missing(cat,request.form) or not desc or len(desc)>1500:
                    abort(400)
                answers=[q+' — '+request.form[q].strip() for q in active[cat]]
                if any(len(x)>240 for x in answers):
                    abort(400)
                body='\n'.join([desc]+answers)
                tid=db.execute("insert into tickets(owner,category,body,state) values(?,?,?,'Новая')",
                               (user,cat,body)).lastrowid
                state,note='Новая','Зарегистрирована'
            else:
                db.execute('begin immediate')
                tid=request.form['id']
                row=db.execute('select * from tickets where id=?',(tid,)).fetchone()
                if not row or (role=='student' and row['owner']!=user):
                    abort(403)
                state=ACTIONS.get((role,row['state']),{}).get(op)
                if not state:
                    abort(403)
                note=request.form.get('note','').strip()
                if len(note)>1500 or (not note and op not in ('Принять','Подтвердить')):
                    abort(400)
                db.execute('update tickets set state=? where id=?',(state,tid))
                note=op+(' · '+note if note else '')
            db.execute('insert into events(ticket,author,state,note) values(?,?,?,?)',(tid,user,state,note))
            return redirect('/#t'+str(tid))
        rows=db.execute("select * from tickets where owner=? or ?='support' order by id desc",
                        (user,role)).fetchall()
        history={r['id']:db.execute('select * from events where ticket=? order by id',(r['id'],)).fetchall() for r in rows}
        if 'export' in request.args:
            report=Document()
            report.add_heading('Журнал обращений',0)
            for row in rows:
                report.add_heading(f"№ {row['id']} · {row['category']} · {row['state']}",1)
                report.add_paragraph(row['body'])
                for e in history[row['id']]:
                    report.add_paragraph(f"{e['stamp']} UTC · {e['author']} · {e['note']}")
            data=BytesIO()
            report.save(data)
            data.seek(0)
            return send_file(data,download_name='tickets.docx',as_attachment=True)
        return page(rows=rows,history=history,active=active,role=role,categories=categories,
                    actions=ACTIONS, selected=request.args.get('cat'))

def setup_demo(manual=False):
    """Создать учебные записи только для локального запуска."""
    import json
    from getpass import getpass

    keyfile = ROOT / 'demo.local.json'
    database = Path(app.config['DATABASE'])
    if manual and (database.exists() or keyfile.exists()):
        raise SystemExit('Для ввода паролей из отчёта нужна новая копия проекта.')
    if database.exists() and not keyfile.exists():
        raise SystemExit('База уже существует. Восстановите demo.local.json или запустите новую копию.')
    if not keyfile.exists():
        passwords = {}
        for role in ROLES:
            password = getpass(f'Учебный пароль {role}: ') if manual else secrets.token_urlsafe(12)
            if not password.strip():
                raise SystemExit('Пароль не может быть пустым.')
            passwords[role] = password
        with keyfile.open('x', encoding='utf-8') as stream:
            json.dump(passwords, stream, indent=2)
    init(json.loads(keyfile.read_text(encoding='utf-8')))
    print('Данные для входа хранятся локально в src/demo.local.json.')


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description='Локальный прототип UniversityHelpDesk')
    parser.add_argument('--report', action='store_true', help='Ввести учебные пароли из отчёта при первом запуске')
    setup_demo(parser.parse_args().report)
    app.run(host='127.0.0.1', port=5058, debug=False)
