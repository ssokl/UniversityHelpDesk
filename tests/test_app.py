from src.app import app, init, QUESTIONS, connect
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import closing
import csv
import unittest
from io import BytesIO
from docx import Document
from unittest.mock import patch
from src.app import setup_demo

class Workflow(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app.config.update(TESTING=True,DATABASE=Path(tmp.name)/'tests.db')
        init(dict.fromkeys(['student','support','admin'],'test'))
        self.c=app.test_client()

    def test_first_run(self):
        root = Path(app.config['DATABASE']).parent
        app.config['DATABASE'] = root/'local.sqlite3'
        with patch('src.app.ROOT', root), patch('getpass.getpass', return_value='test'):
            setup_demo(manual=True)
            for name in ('student', 'support', 'admin'):
                self.login(name)
            with self.assertRaises(SystemExit):
                setup_demo(manual=True)
            setup_demo()
            self.login('student')

    def post(self,code=302,**data):
        self.c.get('/')
        with self.c.session_transaction() as s:
            data['token']=s['token']
        actual = self.c.post('/',data=data).status_code
        self.assertEqual(actual,code)
        return actual

    def login(self,name):
        self.c=app.test_client()
        self.post(login=name,password='test')
        self.assertEqual(self.c.get('/').status_code,200)

    def test_scenarios(self):
        self.login('student')
        cases=[]
        for cat,fields in QUESTIONS.items():
            self.assertEqual(self.c.get('/',query_string={'cat':cat}).status_code,200)
            for mask in product([0,1],repeat=3):
                answers={q:'пример' for q,b in zip(fields,mask) if b}
                status = self.post(302 if all(mask) else 400,act='Отправить',category=cat,desc='Сбой',**answers)
                cases.append([cat,*mask,3-sum(mask),int(status == 302),int(sum(mask)>=2)])
        with closing(connect()) as db:
            self.assertEqual(db.execute('select count(*) from tickets').fetchone()[0],3)
        with (Path(__file__).parent/'cases.csv').open(encoding='utf-8-sig',newline='') as f:
            expected = list(csv.reader(f, delimiter=';'))[1:]
        self.assertEqual(len(expected), 24)
        self.assertEqual([[str(value) for value in row] for row in cases], expected)

    def test_access_and_states(self):
        self.login('student')
        self.post(act='Отправить',category='Загрузка файла',desc='Ошибка',**{'Название задания':'ИЗ','Размер файла':'1 МБ','Формат файла':'PDF'})
        self.post(403,id=1,act='Принять')
        self.assertEqual(self.c.post('/',data={'act':'Принять'}).status_code,400)
        self.login('support')
        self.post(id=1,act='Принять')
        self.post(400,id=1,act='Предложить решение',note=' ')
        self.post(id=1,act='Уточнить',note='Код ошибки?')
        self.login('student')
        self.post(id=1,act='Ответить',note='413')
        for action in ('Вернуть','Подтвердить'):
            self.login('support')
            self.post(id=1,act='Предложить решение',note='Повторите загрузку')
            self.login('student')
            self.post(id=1,act=action,note='Проверено')
        self.assertIn('Закрыта',self.c.get('/').text)
        journal = Document(BytesIO(self.c.get('/?export=1').data))
        notes = [p.text for p in journal.paragraphs]
        self.assertTrue(any('413' in p for p in notes))
        self.assertEqual(sum('Предложить решение' in p for p in notes), 2)
        with closing(connect()) as db,db:
            db.execute("insert into users select 'other',role,hash from users where login='student'")
        self.login('other')
        self.assertNotIn('413',self.c.get('/').text)
        other = Document(BytesIO(self.c.get('/?export=1').data))
        self.assertEqual(len(other.paragraphs), 1)
        self.login('admin')
        self.post(act='Изменить',category='Загрузка файла')
        self.login('student')
        self.post(403,act='Отправить',category='Загрузка файла')
        self.assertIn('Закрыта',self.c.get('/').text)

if __name__=='__main__':
    unittest.main(verbosity=2)
