from pathlib import Path
from io import BytesIO
from unittest.mock import patch
import os,sys,tempfile,json
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT));(ROOT/'runtime').mkdir(exist_ok=True)


def check_ornith(client):
    import asgi, pharmacist_agent as agent
    from agent_harness import ask

    with patch.dict(os.environ, {'AGENT_FIRST_TOOL_CHOICE':'required-then-auto', 'MODEL_REASONING_EFFORT':'none',
                                 'AGENT_MODEL_OPTIONS':'{"temperature":0.7}'}):
        cfg = asgi.agent_model()
        assert cfg['options'] == {'reasoning_effort':'none', 'temperature':0.7}

        def event(delta):
            return ('data: ' + json.dumps({'choices':[{'delta':delta}]}) + '\n\n').encode()

        long_text = BytesIO(event({'content':'字' * (agent.TEXT_BEFORE_TOOL_LIMIT + 1)}) + b'data: invalid\n')
        answer = BytesIO(json.dumps({'choices':[{'message':{'content':'你好'}}]}).encode())
        with patch.object(agent.urllib.request, 'urlopen', side_effect=[long_text, answer]) as opened:
            assert agent.call_model(cfg, [], True)['content'] == '你好'
        requests = [json.loads(call.args[0].data) for call in opened.call_args_list]
        assert long_text.closed and [r['tool_choice'] for r in requests] == ['required', 'auto']
        assert requests[0]['stream'] and not requests[1].get('stream')
        assert all(r['reasoning_effort'] == 'none' and r['temperature'] == 0.7 for r in requests)

        call = {'id':'c1', 'type':'function', 'function':{'name':'get_latest_review', 'arguments':'{}'}}
        parts = event({'tool_calls':[{'index':0, 'id':'c1', 'function':{'name':'get_latest_review', 'arguments':'{'}}]})
        parts += event({'tool_calls':[{'index':0, 'function':{'arguments':'}'}}]}) + b'data: [DONE]\n'
        with patch.object(agent.urllib.request, 'urlopen', return_value=BytesIO(parts)) as opened:
            assert agent.call_model(cfg, [], True)['tool_calls'] == [call]
            assert opened.call_count == 1

        looped = '可以了。\n' + '還要幫忙嗎？\n' * 4
        trimmed = '可以了。\n還要幫忙嗎？'
        assert agent.trim_repeats(looped) == trimmed
        assert agent.traditional('牙龈') == '牙齦'
        client.post('/api/patients/reset', json={})
        claimed = ask(client, '請查詢', reply='已經查詢。')
        assert claimed['reply'].endswith(agent.NO_TOOL_NOTE)
        assert [m['content'] for m in claimed['model_messages'] if m['role'] == 'user'] == ['請查詢', agent.NO_TOOL_NUDGE]
        with patch.object(agent, 'MAX_ROUNDS', 1):
            ran = ask(client, '看上次檢查', [('get_latest_review', {})], reply=looped)
        assert ran['reply'] == trimmed
        recalled = ask(client, '謝謝', reply=looped)
        assert recalled['reply'] == trimmed
        history = recalled['model_messages'][1:-1]
        assert [m['role'] for m in history] == ['user', 'assistant', 'user', 'assistant', 'tool', 'assistant']
        assert history[3]['tool_calls'][0]['id'] == history[4]['tool_call_id']
        assert history[3]['tool_calls'][0]['function']['name'] == 'get_latest_review'
        assert agent.NO_TOOL_NUDGE not in [m['content'] for m in history]
        run = agent.AgentRun('test', '檢查')
        run.reply = '字' * (agent.MEMORY_REPLY_CHARS + 1)
        interrupted = [{'role':'assistant', 'content':'', 'tool_calls':[call, {**call, 'id':'c2'}]},
                       {'role':'tool', 'tool_call_id':'c1', 'content':'字' * (agent.MEMORY_TOOL_CHARS + 1)}]
        turn = agent.remembered_turn(run, interrupted)
        assert turn[1]['tool_calls'] == [call] and len(turn[2]['content']) == agent.MEMORY_TOOL_CHARS
        assert len(turn[-1]['content']) == agent.MEMORY_REPLY_CHARS
        client.post('/api/patients/reset', json={})
        assert len(ask(client, '你好', reply='你好')['model_messages']) == 2

# The model is scripted (agent_harness), so this checks the agent loop and every guard on its tools, not model quality.
with tempfile.TemporaryDirectory(dir=ROOT/'runtime') as folder:
 os.environ['MEDLINK_RUNTIME']=folder
 os.environ['MEDLINK_REQUIRE_LOGIN']='0'
 from fastapi.testclient import TestClient
 import asgi,pharmacist_agent
 from agent_harness import ask,seed,wait
 model=pharmacist_agent.call_model
 checks=[]
 with TestClient(asgi.app,base_url='http://127.0.0.1') as c:
  check_ornith(c)
  patients=lambda:c.get('/api/patients').json()['patients']
  r=ask(c,'新病人，68歲男性，目前吃 Aspirin',[('create_patient',{'name':'王小華','age':68,'sex':'男'})])
  assert '姓名必須是藥師在對話中寫過的原文' in r['results'][0]['error'] and not patients() and r['patient'] is None
  checks.append('a_name_the_pharmacist_did_not_write_is_refused')
  r=ask(c,'先記一下：他每天早晚擦 Hydroquinone',[('create_patient',{'name':'林小美'})]);assert '姓名必須是藥師在對話中寫過的原文' in r['results'][0]['error']
  r=ask(c,'他叫林小美，30歲女性',[('create_patient',{'name':'林小美','age':30,'sex':'女'}),('add_medications',{'medications':[{'name':'Hydroquinone','frequency':'每天早晚'},{'name':'Tretinoin'}]})])
  assert r['patient']['name']=='林小美' and [m['name'] for m in r['patient']['medications']]==['Hydroquinone'] and any('Tretinoin' in e for e in r['results'][1]['errors'])
  r=ask(c,'再加一次',[('add_medications',{'medications':[{'name':'Tretinoin'}]}),('add_medications',{'medications':[{'name':'Tretinoin'}]})])
  assert '停止重試' in r['results'][1]['error'] and '停止重試' not in r['results'][0]['error']
  r=ask(c,'他從來不擦防曬，每天晨跑',[('update_history',{'add_history':['从不擦防晒']}),('update_history',{'add_history':['從來不擦防曬','每天晨跑']})])
  assert '不要改寫' in r['results'][0]['error'] and r['patient']['history']==['從來不擦防曬','每天晨跑']
  c.post('/api/patients/reset',json={})
  checks+=['names_and_drugs_from_earlier_turns_are_accepted','repeated_tool_errors_tell_the_model_to_stop','history_keeps_the_pharmacists_words']
  text='新病人王小明，68歲男性，電話 0912345678。有高血壓，對 Penicillin 過敏。目前吃 Warfarin 5mg 一天一次、Aspirin 100mg 一天一次。'
  r=ask(c,text,[('search_patients',{'query':'王小明'}),('create_patient',{'name':'王小明','age':68,'sex':'男'}),
                ('update_history',{'add_history':['高血壓'],'add_allergies':['Penicillin']}),
                ('add_medications',{'medications':[{'name':'Warfarin','dose':'5mg','frequency':'一天一次'},{'name':'Aspirin','dose':'100mg','frequency':'一天一次'},{'name':'Ibuprofen'}]}),
                ('run_medication_review',{})])
  p=r['patient'];assert p['name']=='王小明' and p['age']==68 and p['history']==['高血壓'] and [m['name'] for m in p['medications']]==['Warfarin','Aspirin']
  assert r['results'][0]['patients']==[] and any('Ibuprofen' in e for e in r['results'][3]['errors'])
  assert [s['title'] for s in r['steps']][:3]==['藥師 Agent 判斷要做的事','查詢病歷','建立病歷'] and r['steps'][0]['result']=='呼叫 5 個工具'
  review=next(a for a in r['actions'] if a['type']=='review')['job_result'];assert review['status']=='done' and review['assessment']['pairs']
  assert r['alerts'] is not None and 'population_checks' in r['alerts']
  checks+=['one_message_creates_patient_history_medications_and_starts_review','drugs_not_in_the_message_are_refused_individually']
  events=[e for e in p['events'] if e['source']=='藥師對話原文'];assert len(events)==1 and '0912345678' not in events[0]['body'] and '王小明' not in events[0]['body']
  raw=b''.join(f.read_bytes() for f in Path(folder).glob('records.sqlite3*'));assert '王小明'.encode() not in raw and b'0912345678' not in raw
  checks.append('original_words_kept_once_with_name_and_phone_redacted')
  c.post('/api/patients/reset',json={})
  r=ask(c,'新病人王小明，30歲男性',[('create_patient',{'name':'王小明','age':30,'sex':'男'})])
  assert 'confirmed_new_person' in r['results'][0]['error'] and [x['id'] for x in r['patient_candidates']]==[p['id']] and len(patients())==2
  checks.append('same_name_shows_candidates_instead_of_merging_or_duplicating')
  c.post('/api/patients/select',json={'id':p['id']});before=asgi.core.STORE.get(p['id'])
  r=ask(c,'他可以吃 Ibuprofen 嗎？',[('check_drug_combination',{'drugs':['Ibuprofen']})])
  after=asgi.core.STORE.get(p['id']);assert after['version']==before['version'] and len(after['medications'])==2 and len(after['reviews'])==len(before['reviews'])
  quick=next(a for a in r['actions'] if a['type']=='quick_check');assert quick['with_patient'] and quick['job_result']['status']=='done' and r['results'][0]['record_changed'] is False
  assert len(r['results'][0]['pairs'])==3 and r['alerts'] is None
  r=ask(c,'Warfarin 和 Aspirin 可以一起吃嗎？',[('check_drug_combination',{'drugs':['Warfarin','Aspirin'],'include_current_patient':False})])
  assert not next(a for a in r['actions'] if a['type']=='quick_check')['with_patient'] and asgi.core.STORE.get(p['id'])['version']==before['version']
  checks.append('combination_questions_check_without_writing_the_record')
  other=seed(c,'測試乙',[('Metformin','500mg','一天兩次')],age=50,sex='女')['patient']
  r=ask(c,'把 Warfarin 停掉',[('set_medication_status',{'medication_id':p['medications'][0]['id'],'status':'stopped'})])
  assert 'error' in r['results'][0] and all(m['status']=='active' for m in asgi.core.STORE.get(p['id'])['medications'])
  r=ask(c,'測試乙的 Metformin 是 500mg 一天兩次',[('add_medications',{'medications':[{'name':'Metformin','dose':'500mg','frequency':'一天兩次'}]})])
  assert 'update_medication' in r['results'][0]['error'] and len(asgi.core.STORE.get(other['id'])['medications'])==1
  checks+=['writes_only_reach_the_current_patient','existing_drug_is_updated_not_added_twice']
  r=ask(c,'剛剛那位呢？',reply='好的')
  assert any(m['role']=='user' and 'Metformin' in m['content'] for m in r['model_messages'][1:-1]) and r['model_messages'][0]['role']=='system' and '測試乙' in r['model_messages'][0]['content']
  checks.append('recent_turns_and_current_patient_reach_the_model')
  r=ask(c,'幫我抓保栓通的仿單',[('fetch_tfda_insert',{'license':'衛署藥輸字第024959號'})])
  assert '藥師提供' in r['results'][0]['error'] and not r['actions'];checks.append('licence_must_come_from_the_pharmacist')
  r=ask(c,'你好',[('drop_database',{}),('answer_without_tools',{'reason':'打招呼'})],reply='你好，請問要處理哪位病人？[P3]')
  assert '沒有 drop_database' in r['results'][0]['error'] and r['reply'].startswith('你好，請問要處理哪位病人？') and '[P3]' not in r['reply']
  checks+=['unknown_tools_are_reported_back','citations_must_match_sources_found_in_this_message']
  asgi.DEV=True
  r=ask(c,'開發紀錄測試',[('answer_without_tools',{'reason':'測試'})],reply='好')
  entry=json.loads((Path(folder)/'agent-log.jsonl').read_text(encoding='utf-8').splitlines()[-1])
  assert entry['message']=='開發紀錄測試' and entry['reply']=='好' and entry['status']=='done' and entry['model_messages'][0]['role']=='system' and entry['steps'][1]['by']=='answer_without_tools'
  page=c.get('/api/dev/agent-log');assert page.status_code==200 and '開發紀錄測試' in page.text and c.get('/api/bootstrap').json()['dev']
  asgi.DEV=False;assert c.get('/api/dev/agent-log').status_code==404
  checks.append('dev_mode_logs_each_run_and_shows_it')
  pharmacist_agent.call_model=model;asgi.core.MODEL_URL='http://127.0.0.1:9/v1'
  run=wait(c,'/api/agent/'+c.post('/api/agent',json={'message':'新病人王大明'}).json()['id'])
  assert run['status']=='error' and '無法連線' in run['error'] and len(patients())==3
  checks.append('without_a_model_nothing_is_guessed_and_the_error_is_shown')
  c.post('/api/patients/reset',json={})
  r=ask(c,'有一位剛結婚的夫人',[('search_patients',{'query':'王'}),('select_patient',{'patient_id':p['id']})])
  assert '沒有提到' in r['results'][1]['error'] and r['patient'] is None and p['id'] in [x['id'] for x in r['patient_candidates']]
  c.post('/api/patients/select',json={'id':p['id']})
  r=ask(c,'他其實叫王大華',[('update_patient_profile',{'name':'王大華'})])
  assert '編輯基本資料' in r['results'][0]['error'] and asgi.core.STORE.get(p['id'])['name']=='王小明'
  r=ask(c,'新病人陳小芳，40歲女性',[('create_patient',{'name':'陳小芳','age':40,'sex':'女'})])
  r=ask(c,'打錯了，是陳曉芳',[('update_patient_profile',{'name':'陳曉芳'})]);assert r['patient']['name']=='陳曉芳'
  checks+=['agent_selects_only_patients_the_pharmacist_named','only_names_of_patients_created_in_this_conversation_can_be_corrected']
  r=ask(c,'上次檢查結果呢',[('get_latest_review',{'reason':'藥師詢問'}),('select_patient',{})],reply='这次检查还没有结果。')
  assert '參數不正確' not in json.dumps(r['results'],ensure_ascii=False) and '缺少參數' in r['results'][1]['error'] and r['reply']=='這次檢查還沒有結果。'
  assert '仿單原文：目前可檢索' in r['model_messages'][0]['content'] and '沒有的功能：刪除整份病歷' in r['model_messages'][0]['content']
  checks+=['extra_tool_arguments_are_ignored_and_missing_ones_are_named','replies_are_shown_in_traditional_characters','agent_knows_label_count_and_screen_features']
 result={'all_passed':True,'checks':checks,'isolated_runtime':True,'model':'scripted tool calls; no model server'}
 (ROOT/'validation/pharmacist-agent-validation.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(result,ensure_ascii=False))
