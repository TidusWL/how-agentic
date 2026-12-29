"""Feya's inspectable storage: originals, proposed memories, versions and traces."""
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def uid():
    return uuid.uuid4().hex


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY,title TEXT,scope TEXT,created TEXT);
            CREATE TABLE IF NOT EXISTS messages(id TEXT PRIMARY KEY,session_id TEXT,role TEXT,text TEXT,event_time TEXT,created TEXT);
            CREATE TABLE IF NOT EXISTS proposals(id TEXT PRIMARY KEY,data TEXT,status TEXT,created TEXT);
            CREATE TABLE IF NOT EXISTS memories(id TEXT PRIMARY KEY,key TEXT,scope TEXT,title TEXT,value TEXT,kind TEXT,
              source_id TEXT,quote TEXT,event_time TEXT,created TEXT,status TEXT,previous_id TEXT);
            CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,kind TEXT,session_id TEXT,status TEXT,data TEXT,created TEXT);
            CREATE TABLE IF NOT EXISTS calls(id TEXT PRIMARY KEY,run_id TEXT,label TEXT,status TEXT,request TEXT,response TEXT,created TEXT);
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);
            ''')
        from temporal import TemporalMemory
        self.temporal = TemporalMemory(self)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def rows(self, sql, args=()):
        with self.connect() as db:
            return [dict(r) for r in db.execute(sql,args).fetchall()]

    def settings(self):
        return {r['key']:json.loads(r['value']) for r in self.rows('SELECT * FROM settings')}

    def configure(self, values):
        with self.connect() as db:
            for k,v in values.items():
                if k not in ('base_url','model','thinking_disabled','auto_save','writer_mode'):
                    raise ValueError('不支持的设置')
                db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',(k,json.dumps(v)))

    def session(self, session_id):
        rows=self.rows('SELECT * FROM sessions WHERE id=?',(session_id,))
        if not rows: raise ValueError('会话不存在')
        return rows[0]

    def new_session(self, title, scope):
        row={'id':uid(),'title':title,'scope':scope,'created':now()}
        with self.connect() as db: db.execute('INSERT INTO sessions VALUES (:id,:title,:scope,:created)',row)
        return row

    def add_message(self, session_id, role, text, event_time=None):
        row={'id':uid(),'session_id':session_id,'role':role,'text':text,'event_time':event_time or now(),'created':now()}
        with self.connect() as db: db.execute('INSERT INTO messages VALUES (:id,:session_id,:role,:text,:event_time,:created)',row)
        return row

    def messages(self, session_id):
        return self.rows('SELECT * FROM messages WHERE session_id=? ORDER BY created,rowid',(session_id,))

    def source(self, source_id, scope):
        rows=self.rows('SELECT m.*,s.scope FROM messages m JOIN sessions s ON m.session_id=s.id WHERE m.id=?',(source_id,))
        if not rows or rows[0]['role']!='user' or rows[0]['scope'] not in ('global',scope):
            raise ValueError('当前范围不可读取这条来源')
        return rows[0]

    def history(self, scope):
        return self.rows('SELECT m.*,s.scope FROM messages m JOIN sessions s ON m.session_id=s.id WHERE s.scope IN (?,?) ORDER BY m.created,m.rowid',('global',scope))

    def memories(self, history=False):
        where='' if history else "WHERE status='active'"
        return self.rows('SELECT * FROM memories '+where+' ORDER BY created DESC,rowid DESC')

    def active(self, scope):
        rows=[r for r in self.memories() if r['scope'] in ('global',scope)]
        by_key={}
        for r in sorted(rows,key=lambda r:r['scope']!='global'):
            by_key[r['key']]=r
        return list(by_key.values())

    def propose(self, data):
        row={'id':uid(),'data':data,'status':'pending','created':now()}
        with self.connect() as db:
            db.execute('INSERT INTO proposals VALUES (?,?,?,?)',(row['id'],json.dumps(data,ensure_ascii=False),'pending',row['created']))
        return row

    def proposals(self):
        rows=self.rows("SELECT * FROM proposals WHERE status='pending' ORDER BY created DESC")
        for r in rows:
            r['data']=json.loads(r['data'])
            r['impact']=self.preview_impact(r['data'])
        return rows

    def preview_impact(self, data):
        """Read-only preview of the exact memory a pending candidate would replace.

        Mirrors _write's matching rule (same key and scope, active only) without
        writing anything, so the confirm UI can explain a revision before deciding.
        """
        key, scope = data.get('key'), data.get('scope')
        temporal_managed=bool(self.rows(
            'SELECT 1 FROM temporal_events WHERE key=? AND scope IN (?,?)',(key,'global',scope)))
        previous=self.rows("SELECT * FROM memories WHERE key=? AND scope=? AND status='active'",(key,scope))
        target=previous[0] if previous else None
        unaffected=[r for r in self.active(scope) if r['key']!=key]
        return {'is_revision':bool(target),
                'target':{k:target[k] for k in ('id','key','title','value','kind','scope','event_time')} if target else None,
                'old_status':'historical' if target and data.get('event_time','')<target['event_time'] else 'superseded',
                'unaffected_count':len(unaffected),
                'unaffected':[{'key':r['key'],'title':r['title']} for r in unaffected],
                'temporal_managed':temporal_managed}

    @staticmethod
    def _write(db, data):
        if db.execute('SELECT 1 FROM temporal_events WHERE key=? AND scope IN (?,?)',
                      (data['key'],'global',data['scope'])).fetchone():
            raise ValueError('这项安排已按时间管理，请在“有时间范围的安排”中确认日期后更新。')
        previous=db.execute("SELECT * FROM memories WHERE key=? AND scope=? AND status='active'",(data['key'],data['scope'])).fetchone()
        status='active'
        if previous:
            if data['event_time'] < previous['event_time']:
                status='historical'
            else:
                db.execute("UPDATE memories SET status='superseded' WHERE id=?",(previous['id'],))
        row={**data,'id':uid(),'created':now(),'status':status,'previous_id':previous['id'] if previous else None}
        db.execute('INSERT INTO memories VALUES (:id,:key,:scope,:title,:value,:kind,:source_id,:quote,:event_time,:created,:status,:previous_id)',row)
        return row

    def decide(self, proposal_id, accept):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            p=db.execute('SELECT * FROM proposals WHERE id=?',(proposal_id,)).fetchone()
            if not p or p['status']!='pending':raise ValueError('候选已处理或不存在')
            result=self._write(db,json.loads(p['data'])) if accept else None
            db.execute('UPDATE proposals SET status=? WHERE id=?',('accepted' if accept else 'rejected',proposal_id))
        return result

    def edit(self, memory_id, value, kind=None):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            r=db.execute('SELECT * FROM memories WHERE id=?',(memory_id,)).fetchone()
            if not r or r['status']!='active':raise ValueError('请刷新后编辑当前版本')
            data={k:r[k] for k in ('key','scope','title','kind')}
            if kind is not None:
                if kind not in ('preference','fact','pending','note'):raise ValueError('未知记忆类型')
                data['kind']=kind
            data.update(value=value,source_id=None,quote='',event_time=now())
            return self._write(db,data)

    def withdraw(self, memory_id):
        with self.connect() as db:
            db.execute("UPDATE memories SET status='withdrawn' WHERE id=? AND status='active'",(memory_id,))

    def start_run(self, kind, session_id, data, request_id):
        with self.connect() as db:
            db.execute('INSERT INTO runs VALUES (?,?,?,?,?,?)',(request_id,kind,session_id,'running',json.dumps(data,ensure_ascii=False),now()))
        return request_id

    def finish(self, run_id, data, status='completed'):
        with self.connect() as db:
            db.execute('UPDATE runs SET status=?,data=? WHERE id=?',(status,json.dumps(data,ensure_ascii=False),run_id))

    def run(self, run_id):
        rows=self.rows('SELECT * FROM runs WHERE id=?',(run_id,))
        if not rows:raise ValueError('记录不存在')
        r=rows[0];r['data']=json.loads(r['data'])
        r['calls']=self.rows('SELECT * FROM calls WHERE run_id=? ORDER BY created,rowid',(run_id,))
        for c in r['calls']:
            c['request']=json.loads(c['request']);c['response']=json.loads(c['response'])
        return r

    def begin_call(self, run_id, label, request):
        id_=uid()
        with self.connect() as db:
            db.execute('INSERT INTO calls VALUES (?,?,?,?,?,?,?)',(id_,run_id,label,'started',json.dumps(request,ensure_ascii=False),'{}',now()))
        return id_

    def end_call(self, id_, response, status='completed'):
        with self.connect() as db:
            db.execute('UPDATE calls SET status=?,response=? WHERE id=?',(status,json.dumps(response,ensure_ascii=False),id_))

    def export(self):
        # Explicit user export; credentials and connection settings are not included.
        return {t:self.rows('SELECT * FROM '+t) for t in ('sessions','messages','memories','proposals','runs','calls','temporal_events')}
