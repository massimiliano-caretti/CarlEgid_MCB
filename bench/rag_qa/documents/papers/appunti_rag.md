# Appunti sul RAG per i documenti privati

Test del 3 settembre 2025 sul mio archivio: chunk da 400 token con sovrapposizione del 15% hanno dato il miglior
nDCG@10 (0,71), contro 0,64 dei chunk da 1000 token. Il reranker bge-reranker-v2-m3 sui primi 30 candidati ha
aggiunto +0,06 di nDCG ma costa circa 1,2 secondi a domanda sulla CPU.

Le domande con un codice esatto (numero di fattura, matricola) vanno meglio con la fusione BM25 + embedding che con
gli embedding da soli: senza BM25 il codice viene perso quando non e' nel vocabolario del modello.
