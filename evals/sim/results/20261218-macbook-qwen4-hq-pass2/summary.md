# Sim eval qwen4-hq-pass2

provider `openai-compatible:qwen4-hq`, 22 tasks x 1, 20261218-160350

**Success 21/22 (96%)**, mean turns 2.73, mean model calls 4.23, median 2.069 s, p90 6.678 s, median first action 0.702 s, first token median 619.5 ms (p90 983.7; first turn 629.0)

| task | rep | pass | status | turns | calls | s | first action s | first tokens ms |
|---|---|---|---|---|---|---|---|---|
| calc-multiply | 1 | yes | done | 1 | 2 | 0.923 | 0.733 | 672 |
| calc-buttons | 1 | yes | done | 2 | 3 | 1.891 | 0.0 | 594, 479 |
| calc-divide | 1 | yes | done | 1 | 2 | 0.761 | 0.578 | 540 |
| calc-clear | 1 | yes | done | 2 | 3 | 1.833 | 0.624 | 604, 565 |
| calc-chain | 1 | yes | done | 2 | 4 | 3.539 | 0.607 | 539, 506 |
| calc-from-other-app | 1 | yes | done | 1 | 2 | 0.861 | 0.0 | 567 |
| people-phone | 1 | yes | done | 2 | 3 | 1.913 | 0.703 | 666, 661 |
| people-email-by-role | 1 | yes | done | 5 | 8 | 7.359 | 0.794 | 629, 1197, 1222, 601, 541 |
| people-count | 1 | NO | asked | 6 | 8 | 6.691 | 1.075 | 667, 550, 511, 436, 998, 983 |
| people-open-card | 1 | yes | done | 2 | 3 | 2.012 | 0.803 | 714, 732 |
| people-last-row | 1 | yes | done | 3 | 5 | 3.347 | 0.806 | 664, 827, 590 |
| form-fill | 1 | yes | done | 2 | 3 | 2.125 | 0.682 | 628, 675 |
| form-name-only | 1 | yes | done | 2 | 3 | 13.662 | 2.661 | 2557, 10686 |
| form-terms | 1 | yes | done | 2 | 3 | 1.883 | 0.667 | 596, 618 |
| form-plan | 1 | yes | done | 2 | 3 | 1.868 | 0.585 | 553, 585 |
| form-fix-email | 1 | yes | done | 2 | 3 | 1.815 | 0.586 | 543, 584 |
| mail-order-number | 1 | yes | done | 2 | 4 | 2.91 | 0.701 | 666, 536 |
| mail-sum | 1 | yes | done | 4 | 6 | 4.248 | 0.854 | 668, 943, 556, 599 |
| copy-order | 1 | yes | done | 5 | 7 | 4.729 | 0.81 | 642, 885, 785, 488, 530 |
| return-submit | 1 | yes | done | 6 | 8 | 5.755 | 0.89 | 639, 903, 424, 795, 518, 551 |
| people-to-form | 1 | yes | max_turns | 6 | 9 | 6.556 | 0.802 | 621, 990, 521, 845, 822, 497 |
| open-app | 1 | yes | done | 0 | 1 | 0.011 | 0.0 |  |
