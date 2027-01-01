# Order workflow

| status | event | new status |
|---|---|---|
| new | pay | paid |
| new | cancel | cancelled |
| paid | ship | shipped |
| paid | cancel | refunded |
| shipped | deliver | delivered |
| shipped | lose | lost |
| delivered | return | returned |
| lost | refund | refunded |
| returned | refund | refunded |

`cancelled` and `refunded` are final: no event is allowed there.
