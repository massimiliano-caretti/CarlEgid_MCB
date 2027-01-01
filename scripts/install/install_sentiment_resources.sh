#!/usr/bin/env bash
# The resources of social_sentiment (engine/domains/humanities/social_science/sentiment.py), downloaded into the data
# folder, never into the repository (their licences are their own):
#   Sentix 3.1.1 (Basile & Nissim 2013; github.com/valeriobasile/sentix), CC-BY-SA 4.0: the lexicon
#   tweet_sentiment_multilingual, Italian test split (Barbieri et al. 2022, UMSAB; huggingface.co/datasets/mteb),
#   CC-BY 3.0: 870 human-labelled Italian tweets (0 negative, 1 neutral, 2 positive) to evaluate the methods
# Plain text files only (CSV / JSONL): nothing downloaded is executed or deserialised.
set -euo pipefail
DATA_DIR="${1:-$(dirname "$0")/../../data}"
TARGET="$DATA_DIR/socialscience/sentiment"
mkdir -p "$TARGET"
curl -fsSL -A "carlegid-install" -o "$TARGET/sentix_v3.1.1.csv" \
  "https://raw.githubusercontent.com/valeriobasile/sentix/main/data/sentix_v.3.1.1.csv"
curl -fsSL -A "carlegid-install" -o "$TARGET/it_test.jsonl.gz" \
  "https://huggingface.co/datasets/mteb/tweet_sentiment_multilingual/resolve/main/test/italian.jsonl.gz"
head -1 "$TARGET/sentix_v3.1.1.csv" | grep -q "^lemma,score,polarity" || { echo "unexpected Sentix format" >&2; exit 1; }
echo "Installed in $TARGET:"
ls -la "$TARGET"
echo "Licences: Sentix CC-BY-SA 4.0 (cite Basile & Nissim 2013); the test set CC-BY 3.0 (cite Barbieri et al. 2022)."
