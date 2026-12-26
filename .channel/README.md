# Local OpenAI LLM

In HACS, add `https://github.com/JohnTheNerd/hass_local_openai_llm` as a custom
integration after the first release. Select the release with the four-part version.
Both repositories install the same local_openai domain. Keep only one update source.
Preserve the configured Home Assistant integration and its agents. If changing providers
in HACS, install the fork before restarting Core. Verify the warmup option on your agent.

## Contribution to skye-harris/hass_local_openai_llm

[Warm up the rendered conversation prompt during preparation](https://github.com/skye-harris/hass_local_openai_llm/compare/master...JohnTheNerd:hass_local_openai_llm:feat/conversation-prompt-warmup?expand=1)
targets master. The opt-in request renders the HA prompt and tools, asks for one token
and discards the output. Matching turns can wait briefly for an in-flight warmup.
Provider work can cost money and transmit context even for a canceled request.
Run `python -m pytest tests/entities/test_prompt_warmup.py`. Review the comparison,
adapt this description and submit only this feature.

Use [pr/live-context](https://github.com/skye-harris/hass_local_openai_llm/compare/master...JohnTheNerd:pr/live-context?expand=1)
for the standalone live state PR. Base that branch on upstream master. The publisher
leaves it alone. Port changes separately to feat/live-context in this fork.

## Channel details

house/device-context is stacked on the feature and adds the optional
local_openai.prepare_prompt action for clients that know the source device. This removes
the fixed-device selector on the combined branch. Rebase it onto the warmup branch if
you change the generic logic. When Core preparation supports the caller, revisit the bridge
in both repositories together.

feat/live-context is stacked on house/device-context because warmup moved provider
selection into shared request preparation. Keep live state in that shared path.
Enable **Include live home state in the system prompt** on a conversation agent
using Device control. Both preparation and the actual request send exposed states
and any optional template output to the model. Changing state can shorten cache hits.
Test with tests/entities/test_live_context.py, including the warmup comparisons.

The version uses upstream's three-part integration version with a fourth channel number.
The first is 1.18.0.1. The workflow publishes a GitHub release with local_openai.zip built from
the integration subtree. Rerun to retry a missing release after a successful branch push.

## Maintenance

Enable Actions on this fork. Run **Publish Local OpenAI LLM** manually on the default branch to seed the channel.
The workflow also runs daily. Keep the default branch for tooling. The application follows the
upstream default branch directly, including changes between releases. Avoid the GitHub “Sync fork”
reset option because it can delete the workflow.

Work on the individual feature branches. Fetch before editing because the workflow rebases
those branches, which can invalidate approvals on open pull requests. Push a change there,
then run the publishing workflow again or wait for the daily run. Use the most recent remote head as the
starting point. Branches under `house/` carry deployment choices. Keep them out of upstream PRs.

The generated `combined` branch has the actual source and a lock file recording the upstream and
feature commits. It is rebuilt from scratch on each input change. Never edit it directly.
The runner that tests the changes has read access. Only the publishing job has write access.
Git pushes are atomic within each repository and use explicit leases. Changes to a managed
branch during publication can require a rerun. Each repository updates independently.

On a conflict, inspect the failed run. Rebase the affected branch on its upstream base in a
clean worktree, resolve and test, then push with a lease. Rerun the workflow. When a PR lands,
remove it from STACK in .channel/channel.py and adjust the test selection in the workflow
before deleting its branch. Check whether a remaining house change still needs the hook.
GitHub can deny writes that introduce upstream workflow file changes. Review those separately.
Keep schedules enabled on inactive forks. A successful run with unchanged inputs skips a new build.
