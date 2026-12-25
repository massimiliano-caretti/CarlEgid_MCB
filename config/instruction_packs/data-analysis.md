---
name: data-analysis
description: Analysis of datasets (csv, Excel, scientific data) with statistics and charts
coding: true
triggers: dataset|analizza i dati|analisi dei dati|\.csv|statistic|correlazion|regression|grafic|plot|istogramma|dataframe|pandas|analy[sz]e (the|this|these|my) data|data analysis|correlation|\bcharts?\b|\bgraphs?\b|histogram
---
Procedure to analyse data:
1. Use python_session (the variables persist from one step to the next). First step ALWAYS: load and inspect:
   df.shape, df.dtypes, df.head(), missing values (df.isna().sum()), df.describe(). For unknown files use
   inspect_file first.
2. Clean explicitly and say so: types (dates, numbers with a decimal comma), duplicates, missing values (do not
   drop rows silently: say how many and why).
3. Answer the user's question with precise numbers (means, medians, counts, ranges) and the size
   of the sample. Correlation is not causation: say so when needed. For comparisons between groups also report the
   variability (standard deviation or range) and, if it makes sense, a test (scipy.stats) with the p-value.
4. Charts with matplotlib: one message per chart; a title that states the conclusion; axes with name and unit;
   plt.tight_layout(); figsize (9,5); save in outputs/name.png with dpi 150. Choose: bars for categories, lines for
   time, scatter for relationships, histogram/boxplot for distributions. No pie charts with more than 5 slices.
   To let the user explore the data use show_data (sortable table or interactive chart in the panel).
5. Check suspicious results (percentages > 100, means out of scale, dates in the future) before reporting them.
6. Final answer: 3-5 key results in order of importance, each one with the number that supports it; limitations
   of the analysis; files produced. The code only if the user asks for it.
