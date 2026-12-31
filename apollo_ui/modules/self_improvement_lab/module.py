import json
from datetime import datetime, timezone
from pathlib import Path
import uuid

from apollo_self_upgrade import SelfUpgradeStore, checked_rel, UpgradeError, MAX_FILE


class Module:
 def __init__(self,context=None):
  self.base=Path((context or {}).get('base_dir','.')).resolve()
  self.runtime=(context or {}).get('runtime')
  self.upgrades=SelfUpgradeStore(self.base)
  self.root=self.upgrades.root
 def tools(self):return [
  {'name':'audit_apollo','description':'Read-only bounded audit of eligible sources; lists TODO/FIXME locations, not source text.','parameters':{'type':'object','properties':{}}},
  {'name':'create_proposal','description':'Create a text-only draft improvement proposal; does not alter core.','parameters':{'type':'object','properties':{'title':{'type':'string'},'summary':{'type':'string'},'files':{'type':'array','items':{'type':'string'}}},'required':['title','summary']}},
  {'name':'stage_multi_file_patch','description':'Stage up to 25 allowlisted Python files as a candidate. No active code writes, execution or GitHub publishing.','parameters':{'type':'object','properties':{'title':{'type':'string'},'summary':{'type':'string'},'changes':{'type':'array','items':{'type':'object','properties':{'path':{'type':'string'},'content':{'type':'string'}},'required':['path','content']}}},'required':['title','summary','changes']}},
  {'name':'verify_proposal','description':'Check syntax, exact hashes and source drift. Runtime tests NOT run.','parameters':{'type':'object','properties':{'folder':{'type':'string'}},'required':['folder']}},
  {'name':'list_proposals','description':'List staged proposals.','parameters':{'type':'object','properties':{}}},
  {'name':'snapshot_before_change','description':'Create recovery snapshot before user-approved change.','parameters':{'type':'object','properties':{'name':{'type':'string'}}}},]
 def run(self,a,x):
  x=x or {}
  if a=='audit_apollo':
   candidates=list(self.base.glob('apollo_*.py'))+[self.base/'main.py']
   modules=self.base/'modules';tests=self.base/'tests'
   if not modules.is_symlink():candidates+=list(modules.glob('*/module.py'))
   if not tests.is_symlink():candidates+=list(tests.glob('test_*.py'))
   count=0;mark=[]
   for p in sorted(candidates)[:350]:
    try:
     relative=p.relative_to(self.base).as_posix();checked_rel(relative)
     if p.is_symlink() or p.parent.is_symlink() or not p.is_file() or p.stat().st_size>MAX_FILE:continue
     t=p.read_text(encoding='utf-8');count+=1
    except (ValueError,OSError,UnicodeError):continue
    for n,line in enumerate(t.splitlines(),1):
     if len(mark)>=200:break
     if 'TODO' in line or 'FIXME' in line:
      mark.append({'file':relative,'line':n,'marker':'FIXME' if 'FIXME' in line else 'TODO'})
   return {'python_files':count,'markers':mark,'policy':'bounded_read_only_candidate_audit'}
  if a=='create_proposal':
   title=x['title'];summary=x['summary'];files=x.get('files',[])
   if not isinstance(title,str) or not title.strip() or len(title)>160 or not isinstance(summary,str) or not summary.strip() or len(summary)>6000:raise UpgradeError('Invalid proposal title/summary')
   if not isinstance(files,list) or len(files)>25 or any(not isinstance(f,str) or len(f)>240 for f in files):raise UpgradeError('Invalid suggested paths')
   d=self.root/uuid.uuid4().hex;d.mkdir()
   q={'title':title,'summary':summary,'files':files,'created_at':datetime.now(timezone.utc).isoformat(),'status':'draft_only'}
   (d/'proposal.json').write_text(json.dumps(q,indent=2),encoding='utf-8')
   return {'created':True,'folder':str(d),'status':'draft_only'}
  if a=='stage_multi_file_patch':return self.upgrades.stage(x['title'],x['summary'],x.get('changes'))
  if a=='verify_proposal':
   result=self.upgrades.review(x['folder'])
   result.pop('patch',None)
   return result
  if a=='list_proposals':
   return {'proposals':[str(p) for p in sorted(self.root.glob('*/proposal.json'),reverse=True) if not p.is_symlink() and not p.parent.is_symlink()]}
  if a=='snapshot_before_change':
   if not self.runtime:raise RuntimeError('Runtime unavailable')
   return {'file':self.runtime.create_snapshot(x.get('name','self_improvement'))}
  raise KeyError(a)
 def self_test(self):
  assert any(t['name']=='stage_multi_file_patch' for t in self.tools())
  assert all(t['name'] not in ('export_reviewed','prepare_git_candidate') for t in self.tools())
  return 'Self-improvement staging; owner-only review/export boundary available'
 def build_ui(self,parent=None,ui_context=None):
  from PySide6.QtWidgets import QWidget,QVBoxLayout,QLabel,QListWidget,QPushButton,QTabWidget,QMessageBox,QDialog,QPlainTextEdit,QHBoxLayout
  page=QWidget(parent);outer=QVBoxLayout(page)
  outer.addWidget(QLabel('Apollo Developer Lab — changes remain proposals until approved'))
  tabs=QTabWidget();outer.addWidget(tabs,1)
  proposal_page=QWidget();l=QVBoxLayout(proposal_page)
  lst=QListWidget();l.addWidget(lst,1)
  row=QHBoxLayout();refresh=QPushButton('Refresh Proposals');row.addWidget(refresh)
  review_button=QPushButton('Review candidate…');row.addWidget(review_button);l.addLayout(row)
  def load_proposals():
   lst.clear()
   for record in self.run('list_proposals',{}).get('proposals',[]):lst.addItem(record)
  def review_selected():
   item=lst.currentItem()
   if item is None:return
   folder=str(Path(item.text()).parent)
   try:review=self.upgrades.review(folder)
   except (ValueError,OSError) as exc:
    QMessageBox.information(page,'Candidate not ready',str(exc));return
   if not review['ok']:
    QMessageBox.warning(page,'Static checks failed',json.dumps(review['errors'],indent=2));return
   dialog=QDialog(page);dialog.setWindowTitle('Review exact self-upgrade candidate')
   dialog.resize(850,650);v=QVBoxLayout(dialog)
   note=QLabel('Static checks passed only; runtime tests NOT RUN. Review every change. Neither action installs anything or pushes to GitHub.')
   note.setWordWrap(True);v.addWidget(note)
   v.addWidget(QLabel('Fingerprint: '+review['fingerprint']))
   diff=QPlainTextEdit();diff.setReadOnly(True);diff.setPlainText(review['patch']);v.addWidget(diff,1)
   actions=QHBoxLayout();export=QPushButton('Export reviewed patch');branch=QPushButton('Prepare local Git candidate branch');pretest=QPushButton('Pre-test in Docker');close=QPushButton('Close')
   for b in (export,branch,pretest,close):actions.addWidget(b)
   v.addLayout(actions);close.clicked.connect(dialog.reject)
   def confirm_export(as_branch=False):
    choice='Create a new LOCAL branch, without checking it out or pushing?' if as_branch else 'Export this exact reviewed patch?'
    if QMessageBox.question(dialog,'Owner approval',choice+' Independent tests and merge approval are still required.') != QMessageBox.Yes:return
    try:
     result=(self.upgrades.prepare_git_candidate(folder,review['fingerprint']) if as_branch else self.upgrades.export_reviewed(folder,review['fingerprint']))
    except (ValueError,OSError) as exc:
     QMessageBox.warning(dialog,'Candidate refused',str(exc));return
    message=('Local branch: '+result['branch']+'\nCommit: '+result['commit'] if as_branch else 'Patch: '+result['patch'])
    QMessageBox.information(dialog,'Candidate ready — not installed',message+'\nReview and run isolated CI before approving a merge.')
   def confirm_pretest():
    if QMessageBox.question(dialog,'Owner approval','Test this exact candidate against the live-source baseline in isolated Docker? No installation or release. Unsupported files will be reported, not run.') != QMessageBox.Yes:return
    try:
     from apollo_upgrade_pretest import audit
     info=audit(self.upgrades,review['id'])
     if info['fingerprint']!=review['fingerprint']:raise ValueError('Candidate changed; review again.')
     manager=getattr(self.runtime,'_manager',None)
     record=manager.get_module('workflow_intelligence') if manager else None
     if not record or not record.get('enabled') or not record.get('instance'):raise ValueError('Enable Workflows & Learning first.')
     run=record['instance'].owner_action('start',workflow='self_upgrade_pretest',goal='candidate '+review['id'])
     QMessageBox.information(dialog,'Pretest queued','Run '+run['id']+' — view actual results in Workflows & Learning. Nothing installed.')
    except (ValueError,OSError,RuntimeError,PermissionError,KeyError) as exc:
     QMessageBox.warning(dialog,'Pretest unavailable',str(exc))
   pretest.clicked.connect(confirm_pretest)
   export.clicked.connect(lambda checked=False:confirm_export(False))
   branch.clicked.connect(lambda checked=False:confirm_export(True))
   dialog.exec()
  review_button.clicked.connect(review_selected)
  refresh.clicked.connect(load_proposals);load_proposals();tabs.addTab(proposal_page,'Proposals')
  ideas_page=QWidget();idea_layout=QVBoxLayout(ideas_page)
  explanation=QLabel(
   'Apollo proposes improvements from measured learning gaps. '
   'Nothing is applied or installed without your approval.'
  )
  explanation.setWordWrap(True);idea_layout.addWidget(explanation)
  ideas=QListWidget();idea_layout.addWidget(ideas,1)
  reload_ideas=QPushButton('Refresh Suggested Upgrades')
  propose_idea=QPushButton('Save Selected Idea as Proposal')
  idea_layout.addWidget(reload_ideas);idea_layout.addWidget(propose_idea)
  suggested=[]
  def load_ideas():
   nonlocal suggested
   ideas.clear();suggested=[]
   if manager is None:
    ideas.addItem('Apollo module manager is unavailable.');return
   record=manager.get_module('reasoning_director')
   instance=record.get('instance') if record and record.get('enabled') else None
   if instance is None:
    ideas.addItem('Enable Learning & Reasoning to see suggestions.');return
   suggested=instance.learning.suggestions()
   for item in suggested:
    ideas.addItem(item['title']+' | '+item['why'])
  def save_idea():
   index=ideas.currentRow()
   if not 0<=index<len(suggested):return
   item=suggested[index]
   result=self.run('create_proposal',{
    'title':item['title'], 'summary':item['why']+'\n'+item['next'],
    'files':item.get('files',[])})
   QMessageBox.information(page,'Proposal saved',
                           'Requires approval before implementation:\n'+result['folder'])
   load_proposals()
  reload_ideas.clicked.connect(load_ideas)
  propose_idea.clicked.connect(save_idea)
  tabs.addTab(ideas_page,'Suggested Upgrades')
  # Use existing, verified engines. A single Developer Lab surface now also
  # provides testing, verification and upgrade history without API rewrites.
  manager=(ui_context or {}).get('module_manager') if isinstance(ui_context,dict) else None
  load_ideas()
  if manager is not None:
   for module_id,title in (
    ('verification_engine','Verifier'),
    ('benchmark_suite','Benchmarks'),
    ('upgrade_history','Upgrade History'),
   ):
    record=manager.get_module(module_id)
    instance=record.get('instance') if record and record.get('enabled') else None
    if instance is None or not hasattr(instance,'build_ui'):continue
    try:tabs.addTab(instance.build_ui(parent=tabs,ui_context=ui_context),title)
    except Exception as exc:
     fallback=QWidget();layout=QVBoxLayout(fallback)
     message=QLabel(f'{title} unavailable: {type(exc).__name__}: {exc}')
     message.setWordWrap(True);layout.addWidget(message)
     tabs.addTab(fallback,title)
  return page
