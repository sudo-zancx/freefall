# Sim eval qwen4-hq-pass1

provider `openai-compatible:qwen4-hq`, 22 tasks x 1, 20261218-155908

**Success 20/22 (91%)**, mean turns 2.82, mean model calls 4.5, median 2.71 s, p90 18.137 s, median first action 0.783 s, first token median 730.5 ms (p90 5520.3; first turn 638.0)

| task | rep | pass | status | turns | calls | s | first action s | first tokens ms |
|---|---|---|---|---|---|---|---|---|
| calc-multiply | 1 | yes | done | 1 | 2 | 7.999 | 7.809 | 7728 |
| calc-buttons | 1 | yes | done | 2 | 3 | 1.893 | 0.0 | 577, 734 |
| calc-divide | 1 | yes | done | 1 | 2 | 0.851 | 0.652 | 597 |
| calc-clear | 1 | yes | done | 2 | 3 | 1.802 | 0.598 | 573, 625 |
| calc-chain | 1 | yes | done | 4 | 8 | 18.89 | 0.679 | 571, 512, 6425, 764 |
| calc-from-other-app | 1 | yes | done | 1 | 2 | 2.674 | 0.0 | 1665 |
| people-phone | 1 | yes | done | 2 | 3 | 2.183 | 0.768 | 695, 1079 |
| people-email-by-role | 1 | yes | done | 5 | 8 | 7.39 | 0.825 | 638, 432, 1094, 473, 1027 |
| people-count | 1 | NO | max_turns | 6 | 10 | 41.529 | 2.645 | 613, 880, 6611, 3819, 4407, 8657 |
| people-open-card | 1 | yes | done | 2 | 3 | 2.07 | 0.853 | 801, 852 |
| people-last-row | 1 | yes | done | 2 | 3 | 10.161 | 0.738 | 639, 9138 |
| form-fill | 1 | yes | done | 4 | 5 | 21.098 | 13.434 | 13117, 5644, 570, 727 |
| form-name-only | 1 | yes | done | 2 | 3 | 2.254 | 1.028 | 601, 749 |
| form-terms | 1 | yes | done | 2 | 3 | 1.845 | 0.603 | 571, 679 |
| form-plan | 1 | yes | done | 2 | 3 | 1.844 | 0.591 | 568, 821 |
| form-fix-email | 1 | yes | done | 2 | 3 | 1.981 | 0.733 | 688, 563 |
| mail-order-number | 1 | yes | done | 2 | 3 | 2.746 | 1.25 | 850, 1181 |
| mail-sum | 1 | yes | done | 4 | 5 | 4.987 | 1.09 | 751, 1113, 1046, 609 |
| copy-order | 1 | yes | done | 4 | 6 | 5.25 | 1.339 | 665, 1139, 617, 571 |
| return-submit | 1 | NO | max_turns | 6 | 11 | 11.363 | 0.902 | 631, 926, 977, 500, 652, 597 |
| people-to-form | 1 | yes | max_turns | 6 | 9 | 6.799 | 0.798 | 604, 1049, 513, 955, 920, 498 |
| open-app | 1 | yes | done | 0 | 1 | 0.011 | 0.0 |  |
