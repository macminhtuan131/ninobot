from copy import deepcopy
from dataclasses import replace
import json

import numpy as np
import pytest

from nino_rl import recovery_v4_campaign as campaign
from nino_rl import recovery_v4_campaign_contract as contract
from nino_rl.recovery_training_contract import sha
from test_recovery_campaign import assert_tensor_state_equal, load_model


def test_additional_budget_keeps_replay_capacity(tmp_path):
    request = contract.CampaignRequest.parse(dict(prepared_root=str(tmp_path), transitions=250830))
    assert contract.algorithm(request)['buffer_size'] == 200000
    with pytest.raises(ValueError):
        contract.CampaignRequest.parse(dict(prepared_root=str(tmp_path), transitions=1000001))


def test_resume_requires_same_semantics_and_bank(tmp_path):
    path = tmp_path/'inputs/bank.json'
    path.parent.mkdir()
    value = dict(config={}, envelope={}, v4_config={}, software_identity={}, sampling='finite', splits={},
                 layouts=[dict(id='train', world='/old/path', world_sha256='same', meshes={})])
    path.write_text(json.dumps(value))
    parent = dict(kind='v4', checkpoint_kind='v4', contract_id='107', controller_abi={}, profile={},
        families=['clean'], runtime={}, source_pins=dict(files={'src/nino_rl/nino_rl/recovery_campaign.py': 'old'}),
        request=dict(prepared_root=str(tmp_path), transitions=200000, seed=1, software_fixture=False,
                     learning_starts=1000, episode_transition_limit=400), bank_sha256=sha(path))
    child = deepcopy(parent)
    child['request']['transitions'] = 225072
    child['source_pins']['files']['src/nino_rl/nino_rl/recovery_campaign.py'] = 'new'
    assert contract.resume_compatibility(parent, child)['learning_semantics_unchanged']
    for key in ('profile', 'controller_abi', 'runtime'):
        changed = deepcopy(child)
        changed[key]['changed'] = True
        with pytest.raises(ValueError):
            contract.resume_compatibility(parent, changed)
    changed = deepcopy(child)
    changed['source_pins']['files']['src/nino_rl/nino_rl/recovery_v4_contract.py'] = 'reward changed'
    with pytest.raises(ValueError, match='learning/physics'):
        contract.resume_compatibility(parent, changed)
    path.write_text(json.dumps(dict(value, config=dict(cruise=.9))))
    with pytest.raises(ValueError, match='bank changed'):
        contract.resume_compatibility(parent, child)


def test_filled_replay_continuation_matches_continuous(tmp_path, monkeypatch):
    import os
    prepared = os.environ.get('NINO_V4_CONTINUATION_PREPARED')
    if not prepared:
        pytest.skip('A current immutable prepared bank is required for the TD3 fixture')
    original = contract.algorithm
    def small_replay(request):
        return dict(original(request), buffer_size=1000)
    monkeypatch.setattr(contract, 'algorithm', small_replay)
    monkeypatch.setattr(campaign, 'algorithm', small_replay)
    request = contract.CampaignRequest.parse(dict(prepared_root=prepared, software_fixture=True,
        learning_starts=32, transitions=2400, checkpoint_every=400))
    continuous = campaign.run_train(request, tmp_path/'continuous')
    partial = campaign.run_train(replace(request, transitions=1600), tmp_path/'partial')
    resumed = campaign.run_train(replace(request, resume=__import__('pathlib').Path(partial['checkpoint'])), tmp_path/'resumed')
    a, b = load_model(continuous['checkpoint']), load_model(resumed['checkpoint'])
    assert a.num_timesteps == b.num_timesteps == 2400
    assert a.replay_buffer.size() == b.replay_buffer.size() == 1000
    assert a._n_updates == b._n_updates == 2368
    assert_tensor_state_equal(a.policy.state_dict(), b.policy.state_dict())
    assert_tensor_state_equal(a.actor.optimizer.state_dict(), b.actor.optimizer.state_dict())
    assert_tensor_state_equal(a.critic.optimizer.state_dict(), b.critic.optimizer.state_dict())
    for name in ('observations', 'next_observations', 'actions', 'rewards', 'dones', 'timeouts'):
        np.testing.assert_array_equal(getattr(a.replay_buffer, name), getattr(b.replay_buffer, name))
    assert a.replay_buffer.pos == b.replay_buffer.pos
