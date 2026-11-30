"""Local explained entry over the unchanged published coverage package."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from explain import diagnose

name = 'reserved_trial_public_facade'
path = ROOT/'baseline'/'brace_coverage.py'
if name in sys.modules:
    public = sys.modules[name]
    if Path(public.__file__).resolve() != path:
        raise ValueError('different baseline already loaded')
else:
    spec = importlib.util.spec_from_file_location(name,path)
    public = importlib.util.module_from_spec(spec)
    sys.modules[name] = public
    spec.loader.exec_module(public)

entry = public._entry
runtime = entry.runtime
base = runtime.base


class ExplainedEpisode(runtime.BoundedExceptionEpisode):
    def __init__(self,*args,**kwargs):
        self._current_explanation = None
        super().__init__(*args,**kwargs)

    def _evaluate(self,question,question_sha,index):
        self._current_explanation = None
        decision = self._evaluate_policy(question,question_sha,index)
        if decision['status'] == 'unresolved':
            try:
                detail = diagnose(self._groups,self._survivors(),self._source['ports'],
                    question['x'],self._session.used_ports,self._session.remaining,self._work)
            except base.constructor.WorkLimit:
                # No partial witness; the existing unresolved conclusion stands.
                detail = {'status':'omitted_work_limit', 'scope':'supplied_family_only',
                    'limitation':'No completed diagnostic was obtained within the remaining work grant.'}
            self._current_explanation = detail
            decision = {**decision,'explanation':deepcopy(detail)}
        return decision

    def _evaluate_policy(self,question,question_sha,index):
        return super()._evaluate(question,question_sha,index)

    def _evidence(self,question_sha,index):
        evidence = super()._evidence(question_sha,index)
        if self._current_explanation is not None:
            evidence['unresolvedExplanation'] = deepcopy(self._current_explanation)
        return evidence


class OptionalExplainedEntry(public.OptionalChallengerEntry):
    episode_type = ExplainedEpisode
    local_policy = 'explained-current-v1'

    def __init__(self,source,reader,enabled=False,expected_source=None,work_limit=20000):
        if type(enabled) is not bool:
            raise ValueError('enabled must be a strict boolean')
        # Parent validates/binds the input and builds the unchanged guarded
        # interface without creating an engine. Exactly one enabled engine follows.
        base._validate_source(source)
        frozen = json.loads(base.encoded(source))
        super().__init__(frozen,reader,enabled=False,expected_source=expected_source,
                         work_limit=work_limit)
        if enabled:
            self._engine = self.episode_type(frozen,reader,'challenger',
                expected_source=self.source_sha,work_limit=work_limit)
            initial = self._engine.snapshot()
            self._budget = initial['budget']
            self._contract.update(enabled=True,
                familySHA256=initial['exceptionFamily']['familySHA256'])
        self._contract.update(localResearchPolicy=self.local_policy,
            explanationScope='supplied surviving hypotheses and currently eligible ports only')


__all__ = ['OptionalExplainedEntry']
