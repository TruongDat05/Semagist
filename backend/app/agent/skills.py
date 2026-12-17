"""Modular, composable research workflows selected by automatic intent routing.

Adapted from ARS-Codex (Imbad0202/academic-research-skills-codex):
- Root router & FINER research-question framing (`research_question_agent`)
- Cross-source synthesis & tension inventory (`synthesis_agent`)
- Source verification & read-scope discipline (`source_verification_agent`)
- Adversarial assumption & gap critique (`devils_advocate_agent`)
- Controlled experiment design & statistical rigor (`experiment-agent`)
- Semagist-native mathematical derivation & paper explanation procedures
"""

import re
from dataclasses import dataclass
from typing import Literal, Sequence


ResearchSkillId = Literal['explain', 'derive', 'literature_review', 'compare', 'gap_analysis', 'ideas', 'experiments']
ResponseDepth = Literal['concise', 'standard', 'deep']


@dataclass(frozen=True)
class ResearchSkill:
    label: str
    purpose: str
    guidance: str
    audit_guidance: str
    retrieval_focus: str
    response_structure: str
    default_depth: ResponseDepth = 'standard'
    proposals: bool = False


SKILLS: dict[ResearchSkillId, ResearchSkill] = {
    'explain': ResearchSkill(
        label='Paper & Concept Explanation',
        purpose='explain a paper, method, mechanism, result, or technical concept',
        guidance=(
            'Begin immediately with the substantive answer without any generic preamble or heading such as '
            '"Direct Answer" or "Trả lời trực tiếp". Include motivation, mechanism, dataflow/algorithmic steps, '
            'and practical consequences only as needed to answer the requested question at its requested depth. '
            'Tie every measured value to its exact model variant, dataset split, metric, and setup. '
            'Clearly separate pedagogical intuition or teaching examples from authors’ reported findings.'
        ),
        audit_guidance=(
            'Verify each technical mechanism, dataflow description, and reported number against the cited passage. '
            'Check that variant names, datasets, splits, and metrics match the exact source row/paragraph.'
        ),
        retrieval_focus='definitions, mechanism, architecture, dataflow and directly relevant results',
        response_structure='Core Answer -> Mechanism & Intuition -> Evidence & Setup Scope',
    ),
    'derive': ResearchSkill(
        label='Mathematical Derivation',
        purpose='derive, prove, or work through an equation, bound, variance, gradient, or shape analysis',
        guidance=(
            'Declare all premises, symbol definitions, domains, and vector/matrix orientations or complete shapes '
            '(rows x columns) before computing. Separate paper-sourced premises from user-supplied assumptions and '
            'helper symbols introduced for the proof. Show intermediate equations explicitly and justify each algebraic, '
            'probabilistic, or calculus transformation (e.g. index expansion, conditional expectation, trace identity, '
            'Jacobian/gradient). Explicitly verify boundary cases, invariances (such as softmax shift invariance '
            'softmax(z + c1) = softmax(z), meaning logit gaps rather than common logit scale drive saturation), '
            'and counterexamples (such as rank-1 shared covariance or non-commuting matrices). State clearly both '
            'what the derivation proves under its assumptions and what it does NOT prove for learned correlated parameters.'
        ),
        audit_guidance=(
            'Re-derive key intermediate equations and check matrix dimensions, signs, constants, and boundary cases. '
            'Verify that intermediate expectation/index/Jacobian steps are shown explicitly, invariances (e.g. softmax '
            'shift invariance) are handled accurately, and user assumptions are never attributed to the paper.'
        ),
        retrieval_focus='equation or theorem, symbol definitions, assumptions, dimensions and proof or appendix',
        response_structure='Premises & Notation -> Step-by-Step Derivation -> Boundary Cases, Invariances & Scope Limits',
        default_depth='deep',
    ),
    'literature_review': ResearchSkill(
        label='Literature Synthesis',
        purpose='search for, organize, or synthesize external academic studies on a topic',
        guidance=(
            'Bound the research question and consulted corpus explicitly. Synthesize evidence by methodological theme '
            'rather than sequential paper-by-paper summaries: map convergence, divergence, and cross-paper tensions, '
            'and explain how differences in architecture, assumptions, or evaluation setup account for them. '
            'When citing an external paper, attach its exact API-provided [Paper Title](exact_url) link and source ID. '
            'Explicitly disclose each source’s read scope (full-text vs abstract-only; abstract-only evidence supports '
            'only its explicit statements) and state bounded coverage gaps and what controlled evaluation is still needed.'
        ),
        audit_guidance=(
            'Check that every external paper is attributed to its exact source ID and verified URL, that read scope '
            '(abstract-only vs full-text) is honored without inventing unstated experiments, and that gaps remain bounded '
            'to the consulted corpus.'
        ),
        retrieval_focus='related work, primary methods, evaluation protocols and coverage scope',
        response_structure='Scope & Sources Consulted -> Thematic Synthesis -> Cross-Paper Tensions & Bounded Gaps',
        default_depth='deep',
    ),
    'compare': ResearchSkill(
        label='Methodology Comparison',
        purpose='contrast two or more methods, architectures, papers, or evaluation protocols',
        guidance=(
            'Give each comparator its own checked premises and compare the explicitly requested axes. '
            'If axes are unspecified, choose only the relevant common technical axes from: '
            'problem setting, core mechanism, exactness vs approximation, asymptotic and memory/IO complexity (with '
            'explicit parameter regimes such as SRAM vs HBM or window/kernel size), assumptions, and empirical results '
            '(bound to metric, split, and hardware). Include a compact Markdown comparison table only when helpful and '
            'compatible with the user’s requested length/format. '
            'Explicitly note where missing source details or incompatible benchmarks prevent direct comparison; never '
            'infer unstated experimental numbers.'
        ),
        audit_guidance=(
            'Verify each comparator’s claims against its own paper/external source IDs (never blend properties across '
            'papers). Check parameter regimes in complexity comparisons and confirm numeric comparisons match splits/metrics.'
        ),
        retrieval_focus='distinct mechanisms, shared assumptions, asymptotic/IO complexity and matched evaluation settings',
        response_structure='Comparison Overview & Table -> Axis-by-Axis Analysis -> Trade-offs & Incompatibilities',
        default_depth='deep',
    ),
    'gap_analysis': ResearchSkill(
        label='Critical Review & Gap Analysis',
        purpose='identify assumption limits, failure regimes, or open research gaps',
        guidance=(
            'Distinguish clearly between (1) author-reported limitations, (2) limitations inferred from evaluated scope, '
            'assumptions, or hardware regimes, and (3) open research gaps suggested by cross-paper evidence. '
            'Distinguish the target method’s own constraints from baseline weaknesses or general task difficulty. '
            'For each gap, explain the supporting evidence, untested regime, technical consequence, and what concrete '
            'controlled evaluation would resolve it. Never claim a field-wide gap from incomplete search alone.'
        ),
        audit_guidance=(
            'Reject substituting a baseline’s weakness or task difficulty for the target method’s own limitation. '
            'Verify each inferred gap cites concrete scope evidence and states what remains unestablished.'
        ),
        retrieval_focus='limitations, assumptions, failure cases, evaluation coverage and extensions',
        response_structure='Author-Reported Constraints -> Inferred Scope Limits -> Actionable Research Gaps',
    ),
    'ideas': ResearchSkill(
        label='Research Ideation',
        purpose='formulate novel, falsifiable research hypotheses or directions',
        guidance=(
            'Use only 1-2 directly relevant motivating findings; spend most of the answer on the requested directions, '
            'not a catalogue of historical scores or configurations. For each checked extension paper, explain what '
            'specific component or assumption it contributes and how the proposal differs from simply reusing it. '
            'Ground each proposed direction in a checked paper premise and, when available, the closest checked prior '
            'method. Specify: (1) the concrete mechanism and architectural/algorithmic change, (2) why it addresses the '
            'motivating constraint (including compute/overhead trade-offs), (3) a feasible first test with a '
            'mechanism-matching ablation isolating the key idea from generic capacity/compute, and (4) primary metric '
            'plus an explicit falsification condition. Label every proposal as an untested hypothesis and calibrate '
            'novelty claims strictly to the searched literature.'
        ),
        audit_guidance=(
            'Verify every proposal cites valid supported finding IDs via basis_claim_ids, explicitly labels all new '
            'mechanisms and expected effects as untested hypotheses, includes a mechanism-isolating ablation and '
            'falsification rule, and avoids unsupported novelty claims or fabricated baseline scores.'
        ),
        retrieval_focus='mechanism, motivating constraint, closest precedent, assumptions and limitations',
        response_structure='Grounded Premise & Closest Precedent -> Untested Hypothesis & Mechanism -> Ablation & Falsification',
        proposals=True,
    ),
    'experiments': ResearchSkill(
        label='Experimental Design',
        purpose='design a controlled, falsifiable experiment, ablation, or evaluation protocol',
        guidance=(
            'Frame a falsifiable hypothesis grounded in checked findings. Specify experimental arms that avoid '
            'confounding implementation speed with algorithmic approximation (e.g. separate standard exact attention, '
            'faster exact kernels, and imposed sparsity under matched model depth, width, and parameter budget). '
            'Specify isolated ablations, variance controls (paired/matched inputs across arms, multiple random seeds, '
            'data splits and leakage checks), separate task-quality metrics and actual hardware-cost metrics '
            '(wall-clock latency, peak memory, or IO traffic — not FLOPs alone), uncertainty estimation (e.g. paired '
            'bootstrap CI), and a prespecified decision/noninferiority rule with resource assumptions. Keep chosen '
            'configurations clearly marked as proposed design choices, distinct from historical reported results.'
        ),
        audit_guidance=(
            'Check that proposed arms, controls, variance controls (paired examples/seeds), quality + hardware metrics, '
            'uncertainty estimation, and decision/falsification rule are coherently specified as design proposals tied '
            'to supported factual premises, without masquerading historical scores or unverified claims as facts.'
        ),
        retrieval_focus='mechanism under test, motivating constraint, baselines, datasets and evaluation protocol',
        response_structure='Hypothesis & Controls -> Arms, Ablations & Variance Control -> Metrics, Uncertainty & Decision Rule',
        default_depth='deep',
        proposals=True,
    ),
}

DEPTH_GUIDANCE: dict[ResponseDepth, str] = {
    'concise': 'Follow explicit length and format constraints strictly (e.g., exactly one sentence or a bounded bullet list). Otherwise keep the answer brief and direct while preserving essential equations, [passage_id] citations, and uncertainty caveats. Omit filler or restated summaries.',
    'standard': 'Develop the requested mechanisms, equations, and evidence concisely in well-structured paragraphs without padding or repeating the direct answer. Honor any explicit length/format constraint first.',
    'deep': (
        'Provide an academically rigorous, deep technical treatment covering every requested aspect, non-obvious '
        'intermediate steps, and explicit caveats without boilerplate repetition. Use clear Markdown headings and '
        'compact tables only when helpful and compatible with user constraints. Scale length naturally to question complexity.'
    ),
}

PLANNER_GUIDANCE = (
    'Choose one primary skill and only add secondary skills if the question explicitly asks for those distinct deliverables. '
    'Select from:\n'
    + '\n'.join(f'- {name}: {skill.purpose}.' for name, skill in SKILLS.items())
    + '\nExamples: deriving a bound and designing a test -> ["derive", "experiments"]; interpreting published results -> '
      '["explain"] or ["compare"]; asking about authors’ stated future work -> ["gap_analysis"]; asking for your own '
      'new directions -> ["ideas"]. Infer depth from explicit length requests, technical complexity, and breadth: '
      'use concise for brief facts/summaries, standard for focused explanations, and deep for multi-part derivations, '
      'cross-paper comparisons, literature synthesis, or full experiment protocols.'
)


@dataclass(frozen=True)
class ResearchWorkflow:
    skills: tuple[ResearchSkillId, ...]
    depth: ResponseDepth
    needs_external: bool

    @property
    def guidance(self) -> str:
        lines = [SKILLS[skill].guidance for skill in self.skills]
        if self.depth == 'deep':
            structure = ' | '.join(dict.fromkeys(SKILLS[s].response_structure for s in self.skills))
            lines.append(f'Recommended structure (when compatible with format constraints): {structure}.')
        lines.append(DEPTH_GUIDANCE[self.depth])
        return '\n'.join(lines)

    @property
    def audit_guidance(self) -> str:
        return '\n'.join(SKILLS[skill].audit_guidance for skill in self.skills)

    @property
    def strategy_label(self) -> str:
        names = ' + '.join(SKILLS[s].label for s in self.skills)
        return f'{names} ({self.depth})'

    @property
    def retrieval_focus(self) -> tuple[str, ...]:
        return tuple(SKILLS[skill].retrieval_focus for skill in self.skills)

    @property
    def allows_proposals(self) -> bool:
        return any(SKILLS[skill].proposals for skill in self.skills)

    @property
    def evidence_target(self) -> int:
        return {'concise': 6, 'standard': 8, 'deep': 10}[self.depth]


_FALLBACK_PATTERNS: tuple[tuple[ResearchSkillId, str], ...] = (
    ('literature_review', r'\bliterature review\b|\brelated papers\b|\bprimary studies\b|\bpapers?\b.{0,35}\b(?:extend|extension|build on)\b|tổng quan tài liệu|paper.{0,30}mở rộng|revue de (?:la )?littérature'),
    ('compare', r'\bcompar(?:e|ison)\b|\bcontrast\b|\bversus\b|\bvs\.?\b|so sánh|compar(?:er|aison)'),
    ('derive', r'\b(?:derive|derivation|prove|proof|differentiate|jacobian|gradient|variance|covariance)\b|chứng minh|đạo hàm|démontr(?:er|ez)|dériv(?:er|ation)'),
    ('gap_analysis', r'\b(?:limitations?|research gaps?|failure modes?|open problems?)\b|hạn chế|khoảng trống|lacunes?|limites'),
    ('experiments', r'\b(?:design|propose|plan)\b.{0,55}\b(?:controlled\s+)?(?:experiments?|ablation|protocol|evaluation)\b|thiết kế.{0,30}thí nghiệm|concevoir.{0,30}expérience'),
    ('ideas', r'\b(?:ideas?|hypotheses|research directions?)\b|\bpropose\b|ý tưởng|đề xuất|hướng (?:nghiên cứu|mới)|idées?|hypothèses'),
)
_CONCISE = r'\b(?:briefly|concise|one sentence|single sentence|1\s+(?:sentence|line)|in brief|short answer|tldr)\b|ngắn gọn|gói\s+gọn|(?:một|1)\s+(?:câu|dòng)(?!\w)|(?:giải thích|trả lời|nói|viết|tóm tắt)\s+(?:thật\s+)?ngắn\b|ngắn thôi|ngắn lại|brièvement|en bref'
_DEEP = r'\b(?:step.by.step|in depth|in detail|thoroughly|full derivation|comprehensive)\b|chi tiết|từng bước|en détail|étape par étape'


def resolve_workflow(
    question: str,
    planned_skills: Sequence[ResearchSkillId] = (),
    planned_depth: ResponseDepth | None = None,
    *,
    resolved_question: str = '',
    legacy_intent: str = 'analysis',
    literature_scope: bool = False,
) -> ResearchWorkflow:
    skills = tuple(dict.fromkeys(planned_skills))
    if not skills:
        resolved = f'{question}\n{resolved_question}'
        skills = tuple(skill for skill, pattern in _FALLBACK_PATTERNS if re.search(pattern, resolved, re.I))
        if 'experiments' in skills and 'ideas' in skills and not re.search(r'\b(?:ideas?|research directions?)\b|ý tưởng|idées?', resolved, re.I):
            skills = tuple(skill for skill in skills if skill != 'ideas')
        if legacy_intent == 'ideas' and not any(SKILLS[skill].proposals for skill in skills):
            skills += ('ideas',)
        skills = skills or (('literature_review',) if literature_scope else ('explain',))
    if re.search(_CONCISE, question, re.I):
        depth: ResponseDepth = 'concise'
    elif re.search(_DEEP, question, re.I):
        depth = 'deep'
    elif planned_depth:
        depth = planned_depth
    elif len(skills) > 1 or any(SKILLS[skill].default_depth == 'deep' for skill in skills):
        depth = 'deep'
    else:
        depth = 'standard'
    return ResearchWorkflow(skills, depth, literature_scope)
