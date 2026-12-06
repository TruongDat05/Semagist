"""Prepare supplied QASPER files; measure checksums rather than copying templates."""
import argparse
import hashlib
import json
from pathlib import Path
from research.datasets.qasper import read_qasper,select_questions,OFFICIAL_QASPER_VERSION,OFFICIAL_QASPER_REVISION


def prepare_dataset(input_path, split, output, limit=None, seed=42, exclude_subset=None):
    papers,checksum=read_qasper(input_path,split)
    excluded=[]
    if exclude_subset:
        excluded=json.loads(Path(exclude_subset).read_text())['paper_ids']
    selected=select_questions(papers,limit or (100 if split=='test' else 30),seed,excluded_papers=excluded)
    output=Path(output)
    output.mkdir(parents=True,exist_ok=False)
    encoded=json.dumps(papers,ensure_ascii=False,indent=2).encode()
    (output/'papers.json').write_bytes(encoded)
    manifest=dict(dataset='allenai/qasper',version=OFFICIAL_QASPER_VERSION,git_revision=OFFICIAL_QASPER_REVISION,
        split=split,source_file=Path(input_path).name,sha256=checksum,papers_sha256=hashlib.sha256(encoded).hexdigest(),
        papers=len(papers),questions=sum(len(p['questions']) for p in papers),provenance='user_supplied_measured_file')
    (output/'manifest.json').write_text(json.dumps(manifest,indent=2))
    subset=dict(split=split,seed=seed,question_ids=[q['question_id'] for p in selected for q in p['questions']],
        paper_ids=[p['paper_id'] for p in selected],excluded_paper_ids=excluded,dataset_sha256=manifest['papers_sha256'])
    (output/'subset-pilot.json').write_text(json.dumps(subset,indent=2))
    return manifest


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',required=True);p.add_argument('--split',required=True,choices=['train','dev','test'])
    p.add_argument('--output',required=True);p.add_argument('--limit',type=int);p.add_argument('--seed',type=int,default=42)
    p.add_argument('--exclude-subset',help='Dev subset manifest whose papers must be excluded from test')
    a=p.parse_args()
    print(json.dumps(prepare_dataset(a.input,a.split,a.output,a.limit,a.seed,a.exclude_subset),indent=2))


if __name__=='__main__': main()
