# Reading notes — sequence models

## Attention Is All You Need (Vaswani et al., 2017)

The Transformer drops recurrence and convolutions and relies only on attention. The base model has 6 encoder
and 6 decoder layers, model dimension 512 and 8 attention heads; it reached 27.3 BLEU on WMT 2014
English-to-German, and the big model 28.4 BLEU, trained in 3.5 days on 8 P100 GPUs.

## Mamba (Gu and Dao, 2023)

Mamba is a selective state space model: the state space parameters depend on the input, so the model can choose
what to keep. It scales linearly with the sequence length and reports about 5x higher inference throughput
than Transformers of similar size.

## My takeaways

For long documents on a single consumer GPU, linear-time models are attractive; retrieval (RAG) remains the
cheapest way to ground answers in private documents.
