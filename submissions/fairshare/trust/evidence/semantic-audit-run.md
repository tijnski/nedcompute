# Observed local semantic-audit qualification

Executed code revision: 50d1d250144015733c6ab04d13f9777748984193.
Base revision: c09a243038777c97bc7afbf9d6c8f5d36fe99477.
Environment: Python 3.14.7, OpenSSL 4.1.0, macOS ARM64. Synthetic records only.

Commands and observed results:

    python3 -W error::ResourceWarning -m unittest discover -s submissions/fairshare/trust/tests -v
    Ran 22 tests in 7.752s
    OK

The process exited successfully. At finalization a ResourceWarning reported
an unclosed SQLite connection in the combined run; the five new tests passed
separately without that warning. This is not a warning-free full suite.

    ruff check --select E,F,I,UP,B --target-version py310 --line-length 110 submissions/fairshare/trust/semantic_audit.py submissions/fairshare/trust/tests/test_semantic_audit.py
    All checks passed!

    python3 -m submissions.fairshare.trust.demo

Observed base demo: 3/4 audit nodes online; quorum_valid=true;
two_votes_valid=false; inclusion_verified=true; consistency_verified=true;
replay_rejected=true; bft_consensus=false; first checkpoint size 5,
final size 10; 1250 micro-EUR net credit for provincie and equal debit for
uitvoering; no independent execution verification. No live API call.

The five new semantic tests separately exercised replay, operator approval,
modified receipt and settlement rejection, and the 3/4 paired-vote profile.
No shared runtime/dashboard/evaluation integration, real data, real payment
or production consensus was tested.
