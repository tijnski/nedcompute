# Distributed market validators

The independent worker demo supports the `onegov-market-distributed/v1` profile. Four independently hosted validators each hold one Ed25519 voting key, a WAL-mode SQLite ledger and the durable vote lock for the next height. Every validator applies the existing market transitions locally and checks the transaction and state roots before voting. The sequencer coordinates proposals and assembles three valid votes into a certificate. A returning validator replays certified history into its own database before it participates again.

The sequencer has a separate RPC credential. Requests and replies are signed with distinct domains, bound to the genesis, target validator, operation, payload digest and request challenge. Workers already verify the resulting certificate and state root before admitting GPU work. Validators listen on loopback and remote calls use host-authenticated SSH forwarding. Leave each voting key and validator directory under its node operator's OS identity. Use independent service users or explicit confinement for any processes sharing a host.

The deployment has one sequencer. A stopped sequencer needs operator recovery. Conflicting partial vote locks halt progress rather than switching proposals. A partition with fewer than three reachable validators halts finality. This profile was rehearsed on four separate machines with node-local voting keys and one sequencer; the published evidence is a [summary](../../evidence/physical-runtime/DISTRIBUTED_VALIDATORS.md). It is not a qualification of independent organisational custody, and it uses classical votes without the blob ledger. The confidential-audit ledger remains a separate profile.

## Enrollment and start

Provision the independent workers using the [physical compute guide](PHYSICAL_COMPUTE.md). Use a new controller directory and fresh worker directories for the distributed genesis. Install the pinned Python dependencies and use the same checked-out source and catalogue on each validator host. Run the following on each host with a distinct `VALIDATOR_ID` from `ministerie`, `uitvoering`, `provincie` and `gemeenten`. Set `VALIDATOR_STATE` to a new private directory on that host.

~~~sh
export PYTHONPATH="$PWD/tooling:$PWD"
umask 077
.venv-secure/bin/python -m inferentienet.onchain_market.validator_node enroll \
  --identity "$VALIDATOR_ID" --state "$VALIDATOR_STATE" > validator-public.json
~~~

Transfer the public enrollment records to the controller over the administrative channel. Make `validators.json` with an entry for each identity, containing its `public_key` and a distinct controller-local `url`. For example, the `ministerie` URL can be `http://127.0.0.1:21510` and subsequent forwards can use ports 21511 through 21513. Keep the voting keys on their own machines.

~~~sh
.venv-secure/bin/python -m inferentienet.compute_worker.demo \
  --nodes "$NETCOMPUTE_STATE/nodes.json" --validators "$NETCOMPUTE_STATE/validators.json" \
  --state "$NETCOMPUTE_STATE/controller" --prepare "$NETCOMPUTE_STATE/genesis.json"
~~~

The returned fingerprint identifies the public genesis. Distribute that file to the workers and validators, and verify the fingerprint separately through the trusted administrative channel. Start the validators with their existing state directories and the confirmed `TRUSTED_MARKET_GENESIS`.

~~~sh
.venv-secure/bin/python -m inferentienet.onchain_market.validator_node serve \
  --identity "$VALIDATOR_ID" --state "$VALIDATOR_STATE" --genesis genesis.json \
  --genesis-hash "$TRUSTED_MARKET_GENESIS" --port 21438
~~~

Run each forward from a management shell. The sequencer process needs the loopback endpoints and its RPC key. Keep SSH administrator credentials outside its service identity.

~~~sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:21510:127.0.0.1:21438 mac-mini
~~~

Start the remaining three forwards and the independent workers. Both preparation and execution use the same `--validators` file and controller directory.

~~~sh
.venv-secure/bin/python -m inferentienet.compute_worker.demo   --nodes "$NETCOMPUTE_STATE/nodes.json" --validators "$NETCOMPUTE_STATE/validators.json"   --state "$NETCOMPUTE_STATE/controller" --dashboard
~~~

For a two-site benchmark and replay export, launch the same command with `--output "$NETCOMPUTE_STATE/market.json" --samples 1` while both workers have fresh offers. The benchmark temporarily reserves the other site for each sample. Long tests can exhaust short offer leases, which the regular scheduler treats as deferred capacity.

~~~sh
.venv-secure/bin/python -m inferentienet.compute_worker.demo   --verify "$NETCOMPUTE_STATE/market.json" --genesis "$TRUSTED_MARKET_GENESIS"
~~~

To rehearse a failure, stop one validator on its host and submit an approved workload. Three votes can finalize it. Stop another validator and inspect the quorum failure, then restore both daemons with their original keys and SQLite files. They catch up from a certified replica on the next sequencer operation. Keep the ledger and vote locks intact across restarts.
