"""Editorial index. Rules and numerical results remain in their original sources."""
from pathlib import Path
import re

# id, document, results directory, family, status, question, finding, lesson
ROWS = [
('batch-01','batches/01-single-asset-timing.md','research/batch-01','추세·타이밍','미채택','공개된 타이밍 규칙으로 TQQQ의 손실과 회복을 개선할 수 있을까?','일부 모멘텀 모델의 수익은 높았지만 낙폭과 회복기간을 함께 개선하지 못했다.','한 기간의 수익률보다 여러 시작점에서의 낙폭과 회복을 함께 확인해야 한다.'),
('batch-02','batches/02-bll-technical-rules.md','research/batch-02','추세·타이밍','미채택','장기 이동평균의 최근 성과는 다른 기간에도 유지될까?','최근 10년의 강점이 전체·스트레스·롤링 기간에서 일관되게 이어지지 않았다.','좋았던 기간 하나를 선택하는 것과 견고한 규칙을 찾는 것은 다르다.'),
('batch-03','batches/03-multi-asset-allocation.md','research/batch-03','다중자산','미채택','여러 자산으로 분산하면 성장과 방어를 함께 얻을 수 있을까?','GTAA와 GEM은 손실을 줄였지만 VO 성장 목표를 대체할 만큼 수익을 유지하지 못했다.','낮은 위험을 위한 전략과 높은 장기 성장을 위한 전략은 목적을 나누어 평가한다.'),
('batch-04','batches/04-paa2.md','research/batch-04','다중자산','미채택','시장 전반의 약세에 비례해 방어하면 회복까지 빨라질까?','PAA2의 낮은 낙폭이 수익과 장기 미회복 구간의 개선으로 이어지지는 않았다.','낙폭의 깊이뿐 아니라 이전 고점을 회복하는 데 걸린 시간도 중요하다.'),
('batch-05','batches/05-moving-average-vo.md','research/ma-vo','VO 확장','미채택','이동평균을 VO에 결합하면 더 안정적인 개선이 생길까?','458개 변형에서 관찰한 일부 개선은 인접 파라미터와 다른 구간에서 유지되지 않았다.','가장 높은 값 하나를 사후 선택하지 않고 주변 설정에서도 효과가 유지되는지 본다.'),
('batch-06','batches/06-defensive-allocation.md','research/batch-06','다중자산','미채택','VAA와 DAA의 빠른 방어는 장기 성장에도 도움이 될까?','위기 방어에는 성과가 있었지만 수익·회복·비용 조건에서 VO 대체 기준에 못 미쳤다.','급락 방어 성공만으로 전체 투자 목적을 달성했다고 판단하지 않는다.'),
('batch-07','batches/07-flexible-asset-allocation.md','research/batch-07','다중자산','미채택','수익·변동성·상관을 함께 고려한 FAA는 독립 비교군을 이길까?','위기 방어는 확인됐지만 최근·롤링·비용 게이트를 모두 통과하지 못했다.','먼저 전략 자체의 목적과 비교군으로 평가한 뒤 저장소 내 역할을 판단한다.'),
('batch-08','batches/08-vo-bull-participation.md','research/vo-bull-participation','VO 확장','미채택','상승 참여를 높이는 68개 변형은 반복 가능한 개선일까?','개선이 주로 2020년 한 사건에 집중됐고 닷컴 구간 방어가 약해졌다.','같은 사건이 여러 롤링 창에 들어가도 독립적인 성공 사례 여러 개로 세지 않는다.'),
('batch-09','batches/09-erc-8etf.md','research/batch-09','다중자산','실행 실패','동일 위험기여 포트폴리오를 사전등록 오차 이내로 재현할 수 있을까?','첫 신호에서 위험기여 오차 허용치를 넘겨 성과를 생성하지 않았다.','수치 재현에 실패하면 허용오차를 사후 완화하지 않고 실패 자체를 기록한다.'),
('batch-10','batches/10-permanent-portfolio.md','research/batch-10','다중자산','외부 참고','Permanent Portfolio의 15/35 밴드는 거래를 줄이며 목적을 달성할까?','연례 동일비중 대비 독립 기준을 통과해 저위험 목적의 외부 참고 전략으로 남겼다.','VO를 대체하지 않더라도 다른 투자 목적에서 의미 있는 전략일 수 있다.'),
('batch-11','batches/11-jordan-ixic-three-percent.md','research/batch-11','급락 대응','미채택','나스닥 -3% 규칙과 TQQQ 비중 변형은 원래 목적을 달성할까?','최근·롤링·낙폭과 VO 비교 기준을 통과하지 못했다.','같은 이름의 전략도 판본과 실제 규칙을 분리해서 비교해야 한다.'),
('ixic-crash-rebound','ixic-crash-next-day-rebound.md','research/ixic-crash-rebound','구간 분석','연구 기록','IXIC -3% 급락 다음 날의 반등 강도로 이후 방향을 판별할 수 있을까?','낙폭의 50% 회복과 다른 임계값 모두 5~252거래일 후속 방향을 일관되게 구분하지 못했다.','위기 중 겹치는 사건과 시장 체제를 분리하지 않으면 하루 반등의 예측력을 과장할 수 있다.'),
('batch-12','batches/12-vo-boundary-buffers.md','research/vo-boundary-buffers','VO 확장','미채택','VO 경계의 짧은 감축·복귀 왕복을 줄이면 CAGR과 MDD도 개선될까?','최소 유지기간은 왕복을 줄였지만 MDD를 개선하지 못했고 CAGR을 낮췄다.','거래 횟수 감소와 투자 성과 개선은 별도로 검증해야 한다.'),
('batch-13','batches/13-vo-rebound-entry.md','research/vo-rebound-entry','VO 확장','미채택','실제 매수가 손절을 붙인 급반등 재진입은 안전할까?','최근 수익은 개선됐지만 약세장 반복 손절과 갭이 누적되어 MDD와 롤링 최악값이 악화됐다.','한 번의 손실 제한과 전략 전체 MDD 제한은 다르며 재진입 빈도까지 함께 검증해야 한다.'),
('batch-14','batches/14-vo-consecutive-up.md','research/vo-consecutive-up','VO 확장','미채택','연속 상승 뒤 실제 매수가 손절로 VO 재진입을 개선할 수 있을까?','2·3일형은 반복 손절이 컸고 5일형은 MDD를 보존했지만 수익과 롤링 결과가 낮았다.','신호를 늦추면 휩쏘는 줄지만 반등 참여도 늦어지는 절충을 함께 평가해야 한다.'),
('batch-15','batches/15-vo-v-recovery-controls.md','research/vo-v-recovery-controls','VO 확장','운용 addon','빠르게 재진입하면서 약세장 반복 손실을 제한할 수 있을까?','5/20 상향돌파를 구간당 한 번만 허용한 규칙은 원래 화면을 실패했지만 사용자 공격형 프로필을 통과해 현재 운용 addon으로 활성화했다.','진입 정확도보다 같은 위험 구간에서 재시도 횟수를 제한하는 편이 더 효과적이었다.'),
('batch-17','batches/17-fixed-weight-leveraged-allocation.md','research/batch-17','고정 자산배분','연구 기록','TQQQ·QQQ·현금을 고정비중으로 유지하면 어떤 비율과 거래 주기가 견고할까?','15~20% TQQQ의 넓은 밴드 영역은 QQQ보다 전체 위험·수익이 나았지만 임계값과 소수 사건에 민감했고, 50:50과 고빈도 거래는 장기 손실이 컸다.','레버리지 constant-mix는 자주 맞출수록 안전한 것이 아니며 긴 하락장에서 반복 매수 위험을 확인해야 한다.'),
('batch-18','batches/18-unlevered-toss.md','research/unlevered-toss','다중자산','연구 기록','레버리지 없이 QQQ의 장기 성장과 손실을 함께 관리할 수 있었을까?','QQQ의 21일 변동성에 맞춘 비중 조절은 전체 연복리와 낙폭을 개선했으나 최근 10년에는 보유 수익에 못 미쳤다.','긴 하락장에서 보존한 자산과 급반등에서 놓친 수익을 구분하고 같은 시작일로 비교한다.'),
('batch-19','batches/19-vo-frontier.md','research/vo-frontier','VO 확장','연구 기록','QQQ 신호로 VO의 손실을 줄이거나 상승 참여를 늘릴 수 있을까?','81개 설정 중 성장 조건을 통과한 하나도 인접 기간과 연도 제외 검사에 취약했다.','전체 수익과 함께 목표가 달라진 횟수와 특정 연도의 기여를 확인한다.'),
('batch-20','batches/20-us-lab.md','research/us-lab','미국 시장','연구 기록','미국 주식에 언제 돈을 넣고 빼며 어떤 업종을 담을까?','SPY 12회 분할매수는 최악의 1년 손실을 줄였지만 원금 손실 빈도는 높아졌다.','목돈 투자, 정기 인출, 발표 일정과 업종 선택을 서로 다른 질문으로 나눴다.'),
('batch-21','batches/21-us-stress.md','research/us-stress','미국 시장','연구 기록','어떤 위험 신호가 실제 투자와 생활비 인출에 도움이 됐나?','QQQ 양봉 과반 조건은 일부 추가 매수 손실을 줄였지만 거래 차이가 난 구간은 9번뿐이었다.','변동 위험 예측과 매도 효과, 추가 매수와 현금 보유 효과를 분리했다.'),
('vo-upside','vo-upside-recovery.md','research/vo-upside-directional','VO 확장','미채택','급반등 때 VO 감축을 일찍 해제하면 장기 성과가 개선될까?','재현 가능한 366개 방향 우세형은 닷컴 방어·롤링 최악값·회복·비용을 함께 개선하지 못했다.','생성 코드가 없는 과거 후보 수치는 폐기하고 전체 기간에서 재현 가능한 결과만 사용한다.'),
('vo-sgov','vo-sgov-cash-sleeve.md','vo-sgov','VO 확장','연구 기록','현금 구간을 SGOV로 바꾸면 비용 후에도 이익일까?','연구 기간의 최종 자산은 증가했지만 추가 거래 비용이 이익의 상당 부분을 소모했다.','현금 수익의 보강과 방어 규칙 자체의 개선을 구분한다.'),
('vo-regimes','vo-regime-returns.md','vo-regimes','구간 분석','연구 기록','VO 변동성 밴드가 유지되는 동안 TQQQ는 어떻게 움직였을까?','밴드별 구간 수익은 기간 길이가 달라 단순 평균만으로 기대수익을 해석할 수 없다.','기초자산 구간 등락률은 실제 체결을 반영한 포트폴리오 수익률이 아니다.'),
('vo-tradeoffs','vo-annual-tradeoffs.md','vo-tradeoffs','구간 분석','연구 기록','VO의 연도별 수익과 상승 참여·저변동성 하락 대응의 빈틈은 얼마나 될까?','전체 구간에서 5%p 이상 상승 기회비용이 12개 구간, 100% 목표 비중 중 10% 이상 낙폭이 71회 관측됐다.','상승 중 감축과 하락 뒤 반등 지연, 전체 낙폭과 하락 확인 후 추가 손실을 구별한다.'),
]
GENERAL = {'README.md','program-summary.md','methodology.md','discovery-protocol.md','promotion-criteria.md','candidates.md','model-census.md','rejected-strategies.md','automation-log.md','batches/README.md'}
STRATEGIES = {
'volatility-allocation':('VO · 변동성 배분','기본 전략 · addon ON','변동성이 커지면 TQQQ 노출을 줄이고, 5/20 상향돌파 때 구간당 한 번 추가 참여한다.'),
'ixic-three-percent-rule':('IXIC 3% 규칙','독립 전략','나스닥 급락 상태와 TQQQ 하락 구간을 결합한다.'),
'value-rebalancing':('VR 5.0 · 가치 리밸런싱','외부 참고','평가금이 목표 밴드를 벗어날 때 수량을 조절한다.'),
'permanent-portfolio':('Permanent Portfolio','외부 참고','주식·장기국채·금·현금을 분산하고 15/35 밴드로 점검한다.'),
}

def catalog(root: Path):
    entries=[]
    for id,doc,result,family,status,question,finding,lesson in ROWS:
        path='docs/research/'+doc
        title=re.sub(r'^\d+차 배치:\s*','',(root/path).read_text().splitlines()[0].lstrip('# '))
        entries.append(dict(id=id,title=title,document=path,results='results/'+result,family=family,status=status,question=question,finding=finding,lesson=lesson))
    return entries

def validate_coverage(root: Path):
    expected={r[1] for r in ROWS}|GENERAL
    actual={str(p.relative_to(root/'docs/research')) for p in (root/'docs/research').rglob('*.md') if 'preregistrations' not in p.parts}
    if actual != expected:
        raise ValueError(f'Research catalog mismatch: unregistered={actual-expected}, missing={expected-actual}')
    known={str(root/'results'/r[2]) for r in ROWS}
    actual_results={str(p.parent) for p in (root/'results').rglob('*') if p.suffix in ('.csv','.json')}
    if actual_results-known:
        raise ValueError(f'Unregistered results: {actual_results-known}')
