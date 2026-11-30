"""Entry integration controls; no installed files or observation services."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parent))
import extension as e


def source(examples=((-1,-1),(1,1))):
    seen={x for x,y in examples}
    return {'id':'local-explained-control','examples':[{'x':x,'y':y} for x,y in examples],
        'domain':list(range(-3,4)),'operations':['add1','sub1','double','square'],
        'maxLength':3,'ports':[{'id':'p'+str(x+3),'label':'input '+str(x),'x':x}
            for x in range(-3,4) if x not in seen]}

def ask(session,x,i):
    return session.handle({'action':'ask','sourceSHA256':session.source_sha,
        'question':{'id':'q'+str(i),'x':x}})


class Integration(unittest.TestCase):
    def test_original_schema_is_checked_before_serialization(self):
        for key in ('examples','domain','operations','ports'):
            s=source();s[key]=tuple(s[key])
            for cls in (e.public.OptionalChallengerEntry,e.OptionalExplainedEntry):
                with self.assertRaises(ValueError):cls(s,lambda r:None,enabled=True)
        s=source();s['examples'][0]['x']=True
        for cls in (e.public.OptionalChallengerEntry,e.OptionalExplainedEntry):
            with self.assertRaises(ValueError):cls(s,lambda r:None,enabled=True)

    def test_reading_parity_and_bound_explanation(self):
        s=source(); streams=[];all_replies=[]
        for cls in (e.public.OptionalChallengerEntry,e.OptionalExplainedEntry):
            calls=[]
            def reader(req):calls.append(req['port']);return None
            session=cls(s,reader,enabled=True)
            replies=[ask(session,x,i) for i,x in enumerate((3,-3,0,2,3,-1))]
            streams.append(calls);all_replies.append(replies)
            for reply in replies:
                self.assertEqual(reply['status'],'evaluated')
                self.assertLessEqual(reply['budget']['receiptChecksUsed'],2)
                self.assertEqual(e.base.digest(reply['evidence']['evidence']),reply['evidence']['hash'])
                if 'explanation' in reply['answer']:
                    self.assertEqual(reply['answer']['explanation'],reply['evidence']['evidence']['unresolvedExplanation'])
        self.assertEqual(streams[0],streams[1])
        for left,right in zip(*all_replies):
            self.assertEqual(left['answer']['status'],right['answer']['status'])
            self.assertEqual(left['answer'].get('value'),right['answer'].get('value'))
        self.assertTrue(any('explanation' in r['answer'] for r in all_replies[1]))

    def test_disabled_binding_detachment_and_no_reset(self):
        s=source(); calls=[]
        session=e.OptionalExplainedEntry(s,lambda r:calls.append(r))
        self.assertEqual(ask(session,3,0)['status'],'disabled');self.assertEqual(calls,[])
        with self.assertRaises(ValueError):e.OptionalExplainedEntry(s,lambda r:None,enabled=1)
        with self.assertRaises(ValueError):e.OptionalExplainedEntry(s,lambda r:None,expected_source='wrong')
        session=e.OptionalExplainedEntry(s,lambda r:None,enabled=True)
        first=ask(session,3,0);original=deepcopy(first)
        first['budget']['remaining']=200
        if 'explanation' in first['answer']:first['answer']['explanation']['status']='forged'
        state=session.handle({'action':'inspect','sourceSHA256':session.source_sha})['state']
        self.assertEqual(state['responses'][0],original['answer'])
        before=state['budget']
        self.assertEqual(session.handle({'action':'reset','sourceSHA256':session.source_sha})['status'],'invalid_request')
        self.assertEqual(session.handle({'action':'inspect','sourceSHA256':session.source_sha})['state']['budget'],before)

    def test_no_partial_certificate_when_work_exhausts(self):
        s=source();session=e.OptionalExplainedEntry(s,lambda r:None,enabled=True)
        original=e.diagnose
        def exhausted(*args):raise e.base.constructor.WorkLimit('controlled work limit')
        e.diagnose=exhausted
        try:reply=ask(session,3,0)
        finally:e.diagnose=original
        self.assertEqual(reply['answer']['status'],'unresolved')
        self.assertEqual(reply['answer']['explanation']['status'],'omitted_work_limit')
        self.assertNotIn('pair',reply['answer']['explanation'])
        self.assertLessEqual(reply['budget']['receiptChecksUsed'],2)


if __name__=='__main__':unittest.main(verbosity=2)
