# Mortgage calculator
What a fixed-rate loan costs each month and in all

## The loan
field: price | House price | number(0, , 1000) | 250000 | What the house costs
field: deposit | Deposit % | slider(0, 50, 1) | 20 | Paid upfront, per cent of the price
field: rate | Yearly interest rate % | slider(0, 10, 0.05) | 3.4
field: years | Length of the loan | select(10 years=10, 15 years=15, 20 years=20, 25 years=25, 30 years=30) | 25

## Costs
field: fees | One-off fees | number | 3500 | Notary, survey, bank
field: insurance | Home insurance | check | yes | 0.25 % of the price a year
field: first | First payment | date | today

out: Monthly payment | if(rate = 0, loan / (years*12), loan * (rate/1200) / (1 - pow(1 + rate/1200, -years*12))) + if(insurance, price * 0.0025 / 12, 0) | euro
out: Loan | price * (1 - deposit%) | euro
out: Total interest | monthly_payment * years * 12 - loan - if(insurance, price * 0.0025 * years, 0) | euro
out: Total cost | price + fees + total_interest + if(insurance, price * 0.0025 * years, 0) | euro
out: Interest share | total_interest / total_cost * 100 | percent
out: Last payment | first + years * 365.25 | date
