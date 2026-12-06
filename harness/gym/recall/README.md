# PersonaMem food-ordering recall logs

The 128 JSONL entries in [logs.jsonl](logs.jsonl) contain source provenance, a conversation excerpt, and two synthetic job completion records. Each line is one environment seed. [probes.jsonl](probes.jsonl) is evaluator input, including answer keys. The harness receives only the shuffled preference options and recall questions at evaluation time. [Harbor commands](../README.md#seeded-conversation-and-job-recall)

Conversation snippets and preference statements are from **Bowen Jiang et al., PersonaMem-v2: Towards Personalized Intelligence via Learning Implicit User Personas and Agentic Memory**, distributed under CC BY 4.0. We selected one food or cooking snippet per persona from the text training split, preserved the original role/content messages, created new multiple-choice questions, and added synthetic dated jobs and receipts. This adaptation has its own scoring and does not reproduce the published PersonaMem benchmark scores. [Pinned dataset and authors](https://huggingface.co/datasets/bowen-upenn/PersonaMem-v2/tree/ed956dea41521fc4499acbc63f966e0fd3c053ba) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

To reproduce both committed JSONL files from the repo root:

```sh
mkdir -p .gym/personamem-cache
curl -fL https://huggingface.co/datasets/bowen-upenn/PersonaMem-v2/resolve/ed956dea41521fc4499acbc63f966e0fd3c053ba/benchmark/text/train.csv -o .gym/personamem-cache/train.csv
python3 harness/gym/recall/build.py .gym/personamem-cache/train.csv
```

The builder verifies the source SHA-256, excludes rows marked sensitive by the dataset, uses only self-attributed preferences, and samples distinct personas and preference strings. Distinct distractors come from other selected food or cooking rows. A multiple-choice hit can occur by guessing. Exact receipt recall provides a second, independently scored field. The archived days and jobs are fictional practice data.
