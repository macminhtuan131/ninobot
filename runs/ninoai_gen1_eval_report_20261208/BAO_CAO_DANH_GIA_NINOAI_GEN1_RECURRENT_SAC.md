# Báo cáo Đánh giá Huấn luyện Recurrent SAC và Policy Đóng băng của NinoAI Gen 1 (`src/nino_ai`)

**Ngày lập báo cáo:** 2026-12-08  
**Repo và commit kiểm toán:** `https://github.com/macminhtuan131/ninobot/tree/Collecting-datas` (`HEAD = 51ba56471049e2323015813427021bd3945da66a`)  
**Phạm vi:** Phân tích offline toàn bộ các lượt chạy đã ghi nhận của **NinoAI Gen 1 (`nino_ai_rmbrl_rg_v1`)** gồm `10` campaign huấn luyện/thu thập trên Gazebo (`216` lượt train RL + `128` lượt collect), `5` bộ đánh giá policy đóng băng trên Gazebo (`411` lượt frozen: `fair_benchmark_v1`, `fair_benchmark_v2`, `randomized_v2`, `randomized_v3`, `randomized_v4`), và `1` bộ software fixture độc lập (`50` lượt trên `10` kịch bản unseen).  
**Chuẩn áp dụng:** `principle-explain-the-number`, `technical-writing`, `benchmark-checklist`, `show-me-your-work`, và `AGENTS.md` của repo.  
**Trạng thái an toàn phần cứng:** `hardware_authorized = False` trên mọi cấu hình.

---

## Quyết định điều hành (Đọc trước)

**Quyết định có phạm vi:** **KHÔNG khuyến nghị thay thế `B0` bằng `B4` hay `B8` trên tập OOD hiện tại; CHẤP NHẬN CÓ ĐIỀU KIỆN `B4` (`ninoai_randomized_v4`) cho mục tiêu giảm sai lệch quỹ đạo (CT RMSE) trên tập ID và địa hình ngẫu nhiên chưa thấy; CHƯA CHẤP NHẬN `B8` để triển khai.**

Bằng chứng cốt lõi `[tính lại từ artifact]`:

1. **Trên tập ID (`long_hall`, `ramp_7cm`, `pothole_2cm`, `n=9` lượt/arm/suite):** `B4` đạt `100%` (`9/9`) ở từng suite riêng lẻ trong cả `5` suite Gazebo (chú ý 5 suite dùng `4` mốc `contract_sha256` khác nhau, không gộp thống kê chéo), vượt `B1` về tỷ lệ đạt ở `fair_v1` và `fair_v2` (`9/9` so với `8/9`), và có trung bình `truth_ct_rmse_cm` thấp hơn `B0` ở từng suite (`-0.53 cm` đến `-1.51 cm`; ghép cặp Wilcoxon `p = 0.0391` ở `fair_v1`, `p = 0.0977` ở `fair_v2`, `p = 0.2500` ở `rand_v4`). Xét riêng bản mới nhất `rand_v4` (bản duy nhất không sập actor), lợi thế `CT RMSE` tập ID của `B4` tập trung ở `long_hall` (`4.08` so với `5.79 cm`, thắng `3/3`), còn trên `ramp_7cm` gần hòa (`0.41` vs `0.42 cm`, nhưng `az_rms` tăng `2.82` vs `1.37 m/s²`) và trên `pothole_2cm` nhỉnh kém `B0` (`2.51` vs `2.39 cm`; tổng `5/9` cặp thắng). Ngoài ra `B1` chưa được chạy trong `rand_v4` (trong `fair_v2` ID, `B1` đạt `2.54 cm` và `az_rms = 1.88 m/s²`, tốt hơn `B4` trên cả hai chỉ số này nhưng trượt 1 lượt `pothole_2cm` seed 102).
2. **Trên địa hình ngẫu nhiên chưa thấy (`HELD_OUT_RANDOMIZED`, `n=6` layout/suite):** Bản `rand_v4` (bản duy nhất khắc phục được lỗi actor sập thành hằng số, `std(α_RL) = 0.0634` trên `[0.789, 0.987]`) giúp `B4` thắng `B0` **6/6 layout** về `CT RMSE` (`3.71` so với `4.78 cm`, ghép cặp `p = 0.0312`), đổi lại `az_rms` cao hơn (`4.98` so với `4.33 m/s²`). `B8` giảm nhẹ cả `CT RMSE` (`4.34` so với `4.78 cm`, thắng `4/6`) lẫn `az_rms` (`4.11` so với `4.33 m/s²`).
3. **Trên tập OOD (`S1–S4`, `n=12` lượt/arm/suite):** **Không có bằng chứng `B4` hay `B8` cải thiện tỷ lệ đạt so với `B0`.** Ở hai bộ chuẩn mới nhất, `B0` đạt tỷ lệ cao nhất (`fair_v2`: `B0 8/12` > `B1 7/12` > `B4 6/12` > `B8 5/12`; `rand_v4`: `B0 9/12` > `B8 7/12` > `B4 5/12`). Riêng `S4_combined_extreme` đạt `0/3` cho mọi bộ điều khiển. Hai giới hạn vật lý gây thua ở `S1`/`S3` đã được xác định từ trace: (a) `B4` giảm tốc quá sâu (`α ≈ 0.77–0.85`) làm mất đà khi leo chùm 15 dây cáp hoặc tải lệch +3 kg khiến xe trượt khỏi hành lang `20 cm` hoặc chạm biên `35 cm`; (b) `B8` có tỷ lệ governor ghi đè SAC tới `91.9%–96.8%` và dính `safety_hold > 0` trên `12/27` lượt của `rand_v4` do độ trễ suy luận đụng tải CPU máy chủ (`load avg ≈ 18–20`).
4. **Trên Software Fixture (`n=10` kịch bản unseen, tách riêng hoàn toàn khỏi Gazebo):** `B4` (`9/10` đạt, `CT RMSE = 25.0 mm`, `az_rms = 0.259 m/s²`) cân bằng `B1` (`9/10`, `54.8 mm`, `0.612`) và vượt `B0` (`8/10`, `58.4 mm`, `0.724`), nhưng `B8` rớt xuống `5/10` vì fallback `controlled_crawl` (`α = 0.25`) gây kẹt bánh kéo dài (`prolonged_stall`) dưới lực cản lớn.

---

## 0. Kiến trúc và Công thức Toán học của NinoAI Gen 1 (`src/nino_ai`)

Phần này giải thích bộ điều khiển trước khi trình bày số liệu. Mọi công thức, tên biểu tượng và số dòng đều được đối chiếu trực tiếp tại commit `51ba56471049e2323015813427021bd3945da66a`.

### 0.1 Hai luồng xử lý song song và hai điểm giao nhau

```text
LUỒNG 1 (Cổ điển — Ước lượng tư thế & Bám đường danh định)
  /scan (10 Hz) + /imu/data (50 Hz, khử trọng lực 3D + LPF 5 Hz) + /joint_states (500 Hz)
        │
        ▼
  CausalCorridorEstimator (predict 10 Hz + update_scan tường trái/phải 2.0 m)
        │  -> CorridorPoseEstimate(x, y, yaw, v, yaw_rate)
        ▼
  NominalPathFollower (PD bám tâm y=0, ưu tiên góc lái khi bão hòa bánh xe)
        │  -> (v_nom, omega_nom)
        ├──────────────────────────────────────────────────────────┐
        ▼  [ĐIỂM GIAO 1: SensorSnapshot tại gazebo_env.py:1281]    │ (omega_nom giữ nguyên
                                                                   │  quyền lái cổ điển)
LUỒNG 2 (Học máy nhân quả — Dự báo rủi ro & Bảo vệ)                │
  SensorSnapshot (10 Hz, không chứa ground truth)                  │
        │                                                          │
        ▼                                                          │
  CausalHistoryBuffer.push (kiểm tra tuổi, dấu thời gian, finite)  │
  extract_physics_features -> 18D chuẩn hóa [-5, 5]                │
        │                                                          │
        ▼                                                          │
  GRUTemporalEncoder (hidden 64D -> latent z_t 32D)                │
        │                                                          │
        ├──▶ [Chỉ B6/B8] NinoWorldEnsemble.predict_step -> risk_summary (4D)
        │                                                          │
        ▼                                                          │
  policy_obs (62D = z_t[32] + feat[18] + nom[2] + risk[4] + proj[6])
        │                                                          │
        ▼  [ĐIỂM GIAO 2: Chọn hệ số điều tốc alpha tại runtime.py:708-792]
        │  • B0: selected_alpha = 1.0 (bỏ qua RL và Governor)
        │  • B1: ReactiveGovernor (governor_core.py) -> scale in [0.55, 1.0]
        │  • B4: RecurrentSAC.select_action -> alpha_RL in [min_alpha, 1.0]
        │  • B8: RecurrentSAC -> alpha_RL -> PredictiveReferenceGovernor (8 ứng viên,
        │        NinoWorldEnsemble rollout_batch K=32, H=4, CVaR_0.90) -> selected_alpha
        │                                                          │
        ▼                                                          ▼
  project_slowdown (recovery_v4_contract.py: giới hạn tốc độ & gia tốc bánh xe)
        │  -> projected_cmd = (v_acc, omega_acc)
        ▼
  SafetySupervisor.evaluate (safety.py: 12 cổng kiểm định tất định; override về (0,0))
        │  -> /cmd_vel (10 Hz)
        ▼
  EffortDrive._control_update (effort_drive.py: 500 Hz bản v1-v4 / 1000 Hz bản Q1)
  (động học ngược -> ramp 12 rad/s² -> PI conditional_v1 -> chặn 2.0 Nm -> slew 10 Nm/s)
        │
        ▼
  /wheel_effort_controller/commands -> [tau_L, tau_R] xuống hai bánh xe
```

**Bảng phân nhánh hoạt động theo chế độ (`ControllerMode`, `src/nino_ai/nino_ai/runtime.py:88-93, 708-829`):**

| Chế độ | Enum trong code | Nhánh hoạt động khi `batch.ready == True` | Nhánh bị bỏ qua |
| :---: | --- | --- | --- |
| **B0** | `CLASSICAL = "B0"` | `NominalPathFollower`, `GRUTemporalEncoder` (chỉ ghi trace), `selected_alpha = 1.0`, `project_slowdown`, `SafetySupervisor` | `ReactiveGovernor`, `RecurrentSAC`, `NinoWorldEnsemble`, `PredictiveReferenceGovernor` |
| **B1** | `REACTIVE_GOVERNOR = "B1"` | `NominalPathFollower`, `ReactiveGovernor.update`, `project_slowdown`, `SafetySupervisor` | `RecurrentSAC`, `NinoWorldEnsemble`, `PredictiveReferenceGovernor` |
| **B4** | `RECURRENT_SAC = "B4"` | `NominalPathFollower`, `GRUTemporalEncoder`, `RecurrentSAC.select_action` (`risk_summary = 0`), `project_slowdown`, `SafetySupervisor` | `ReactiveGovernor`, `NinoWorldEnsemble`, `PredictiveReferenceGovernor` |
| **B6** | `PREDICTIVE_GOVERNOR = "B6"` | `NominalPathFollower`, `GRUTemporalEncoder`, `NinoWorldEnsemble` (probe + rollout 7 ứng viên), `PredictiveReferenceGovernor(rl_alpha=None)`, `project_slowdown`, `SafetySupervisor` | `ReactiveGovernor`, `RecurrentSAC` |
| **B8** | `RMBRL_RG = "B8"` | `NominalPathFollower`, `GRUTemporalEncoder`, `NinoWorldEnsemble` (1-step probe trước SAC + rollout 8 ứng viên sau SAC), `RecurrentSAC`, `PredictiveReferenceGovernor`, `project_slowdown`, `SafetySupervisor` | `ReactiveGovernor` |

### 0.2 Năm giai đoạn huấn luyện trong `gazebo_trainer.py`

| Stage | Hàm thực thi (`file:line`) | Cơ chế chính | Đầu ra bắt buộc trên đĩa |
| --- | --- | --- | --- |
| 1. `collect` | `stage_collect` (`gazebo_trainer.py:561-658`) | Thu quỹ đạo Gazebo train/val bằng các lịch chạy `B0`, `B1`, `alpha` cố định (`0.55..0.95`) và `random_walk` trên map tĩnh hoặc ngẫu nhiên. | `collect/collected_trajectories.npz`, `collect/collection_manifest.json` |
| 2. `world_model` | `stage_world_model` (`gazebo_trainer.py:904-1008`) | Huấn luyện trước `GRUTemporalEncoder` (`24` epoch, `lr=3e-3` qua đầu phụ dự báo 1 bước), đóng băng encoder, rồi huấn luyện `NinoWorldEnsemble` 5 thành viên (`40` epoch, `H=5`, `tau_v=0.16`, `tau_w=0.15`). | `world_model/world_model_bundle.pt`, `world_model/world_model_metrics.json` |
| 3. `train_rl` | `stage_train_rl` (`gazebo_trainer.py:1222-1498`) | Huấn luyện online `RecurrentSAC` (`B4` hoặc `B8`) với `SequenceReplayBuffer` (`burn_in=4`, `seq_len=16`). Rollout **Dyna** (`5` bước) **chỉ chạy khi bật cờ `--pretrain-sac`** lúc `update_steps == 0` (`L1285-1311`). Fine-tune WM mỗi `wm_finetune_every` lượt (nếu `> 0`). Chọn `best_model` bằng `BestConvergenceTracker` theo tuple `(window_pass_rate, mean_reward, -mean_az_rms)` khi mọi bucket đạt `window_per_world = 2`. | `train_rl/best_model/{model.pt, world_model_bundle.pt, runtime_meta.json}`, `train_rl/latest_checkpoint/{model.pt, replay_episodes.npz, trainer_state.json}`, `convergence_history.csv`, `best_state.json`, `training_summary.json` |
| 4. `calibrate` | `stage_calibrate` (`gazebo_trainer.py:1501-1631`) | Chạy thử 4–6 preset governor (`balanced`, `smooth`, `agile`, `conservative`, `rl_shield`, `rl_adaptive`) ở chế độ `B8`, chọn preset tối ưu `(mission_pass_rate, -(mean_az_rms + mean_truth_ct_rmse_cm))`. | `calibrate/calibrated_governor.json`, `calibrate/checkpoints/*.json` |
| 5. `export` | `stage_export` (`gazebo_trainer.py:1634-1762`) | Xuất `GRUTemporalEncoder + RecurrentActor` sang NumPy thuần (`max_abs_error < 1e-5` trên 64 mẫu) và đo độ trễ CPU 1 luồng (`120` bước). Lưu ý: không xuất `NinoWorldEnsemble` và `Governor`. | `export/ninoai_actor.npz`, `export/export_report.json` |

### 0.3 Bảng chuẩn hóa 18 Feature nhân quả (`contracts.py:18-81`, `history.py:26-138`)

Mọi feature chuẩn hóa theo công thức `x_norm_i = clip(x_raw_i / scale_i, -5.0, 5.0)` tại tần số `10 Hz`. Đặt `v_L = omega_L * r_L`, `v_R = omega_R * r_R`, `g = 9.80665 m/s²`. Trong Gazebo, `ImuParityTracker` (`gazebo_env.py:292-358`, `50 Hz`) đã quay quaternion khử trọng lực 3 trục và lọc thông thấp bậc 1 (`f_c = 5.0 Hz`, `tau = 1/(2*pi*5) = 0.03183 s`, `alpha_lpf = tau/(tau + dt)`), sau đó nạp `filtered_acc` với `includes_gravity = False`.

| Chỉ số | Tên feature | Đơn vị | Scale `s_i` | Công thức gốc (`history.py:72-128`) |
| ---: | --- | --- | ---: | --- |
| 0 | `v_wheel_m_s` | m/s | 0.40 | `0.5 * (v_L + v_R)` |
| 1 | `yaw_wheel_rad_s` | rad/s | 0.55 | `(v_R - v_L) / L_track` |
| 2 | `yaw_consistency_rad_s` | rad/s | 0.55 | `(v_R - v_L) / L_track - gyro_z` |
| 3 | `wheel_asymmetry` | 1 | 1.00 | `(v_R - v_L) / (abs(v_R) + abs(v_L) + 0.05)` |
| 4 | `vertical_accel_m_s2` | m/s² | 3.00 | `-sin(pitch)*a_x + cos(pitch)*sin(roll)*a_y + cos(pitch)*cos(roll)*a_z - g*I_grav` |
| 5 | `accel_rms_m_s2` | m/s² | 3.00 | `sqrt((a_lin_x² + a_lin_y² + a_lin_z²) / 3)` |
| 6 | `gyro_rms_rad_s` | rad/s | 1.00 | `sqrt((g_x² + g_y² + g_z²) / 3)` |
| 7 | `vertical_jerk_m_s3` | m/s³ | 20.00 | `(a_vert(t) - a_vert(t-1)) / dt` nếu `0 < dt <= 0.15 s`, ngược lại `0.0` |
| 8 | `roll_rate_rad_s` | rad/s | 1.00 | `gyro_x` |
| 9 | `pitch_rate_rad_s` | rad/s | 1.00 | `gyro_y` |
| 10 | `cmd_vel_residual_m_s` | m/s | 0.25 | `prev_accepted_v - v_wheel` |
| 11 | `motor_load_proxy` | ratio | 1.00 | Gazebo: `max((abs(tau_L) + abs(tau_R))/24.0, min(5.0, abs(prev_v - v_wheel)/max_v))` |
| 12 | `nominal_v_m_s` | m/s | 0.40 | `v_nom` từ `NominalPathFollower` |
| 13 | `nominal_yaw_rad_s` | rad/s | 0.55 | `omega_nom` từ `NominalPathFollower` |
| 14 | `prev_requested_alpha` | ratio | 1.00 | `alpha` yêu cầu ở bước `t-1` |
| 15 | `prev_accepted_v_m_s` | m/s | 0.40 | `v_acc` sau projection ở bước `t-1` |
| 16 | `imu_age_s` | s | 0.05 | Tuổi gói IMU (`>= 0`) |
| 17 | `wheel_age_s` | s | 0.05 | Tuổi gói encoder bánh xe (`>= 0`) |

### 0.4 Công thức từng khâu cốt lõi (đối chiếu trực tiếp mã nguồn)

**(1) Ước lượng hành lang và Bộ bám đường `NominalPathFollower` (`gazebo_env.py:83-279`, `10 Hz`):**
- `CausalCorridorEstimator` tích phân trung điểm vận tốc bánh + `gyro_z`, sau đó cập nhật bằng tia LiDAR (`/scan`, `360` tia) khớp OLS 2 vòng (loại nhiễu MAD) với hai tường hành lang cách tâm `2.0 m` (`scan_yaw_gain = 0.60`, `scan_y_gain = 0.70`, `scan_x_gain = 0.25`).
- Tâm quỹ đạo là `y = 0, yaw = 0`. Bộ bám tính `omega_raw = -k_py * y_est - k_pyaw * yaw_est - k_dyaw * yaw_rate`, với `(k_py, k_pyaw, k_dyaw) = (2.60, 2.20, 0.18)` ở `gazebo_shared_075ms.yaml` và `(3.20, 2.60, 0.24)` ở `gazebo_randomized_075ms.yaml` & `gazebo_q1_075ms.yaml`.
- **Bão hòa bánh xe ưu tiên góc lái (`gazebo_env.py:274-278`):** `omega_nom = clip(omega_raw, -omega_max, omega_max)`, rồi cắt vận tốc tiến `v_nom = min(v_raw, v_max, v_wheel_max - 0.5*abs(omega_nom)*L)` để không làm mất mô-men bẻ lái khi gặp dây cáp.

**(2) Động học định danh và Ensemble xác suất `NinoWorldEnsemble` (`world_model.py:67-451, 498-732`):**
- Trạng thái dự báo 7 chiều `x_t = [v, omega, e_y_step, pitch_rate, roll_rate, abs(a_z), motor_load]`.
- Động học định danh `f_nom` dùng trễ bậc 1 (`tau_v = 0.16 s` trong `gazebo_trainer.py:942`, `tau_w = 0.15 s`, `dt = 0.10 s`): `v_{t+1}^nom = v_t + (1 - exp(-dt/tau_v))*(v_cmd - v_t)`, tương tự cho `omega`; suy giảm nhiễu `0.65` cho `(pitch_rate, roll_rate, a_z)` và `load_{t+1}^nom = 0.5*load_t + 0.20*abs(v_cmd)`.
- `M = 5` thành viên MLP 2 lớp `SiLU` (`hidden_dim = 64`, **không dùng `LayerNorm`** để giữ bất đồng OOD), đầu vào `[z_t(32), x_t(7), u(2)] = 41D`, xuất phần dư `Delta_mu_m`, `log_var_m in [-7.0, 2.0]`, và `stall_logit_m`.
- **Gaussian NLL:** `L_NLL = 0.5 * mean(log_var + (x_{t+1} - (f_nom + Delta_mu))² * exp(-log_var))`; tổng loss thêm `0.5 * BCE(stall)` và `0.5 * mean_{h=1..5} L_NLL_h` với **`z_t` đóng băng suốt `H = 5` bước**.
- **Bất định aleatoric và epistemic khi rollout (`world_model.py:312-314, 413-415`):** `var_alea[h] = mean_{m,k}(sigma²_{m,k,h})`, `var_epi[h] = mean_k(Var_m(mu_{m,k,h}))` (`unbiased=False`), và `peak_epistemic = max_h sqrt(sum_d var_epi[h, d])`.

**(3) Recurrent SAC (`learning.py:23-717`) — Phân biệt rõ `alpha_RL` và `alpha_SAC`:**
- **`alpha_RL` (hệ số điều tốc của actor):** Đầu ra squashed Gaussian `a_t = tanh(u) in (-1, 1)` ánh xạ tuyến tính sang hệ số tốc độ dọc: `alpha_RL = min_alpha + 0.5*(clip(a_t, -1, 1) + 1)*(max_alpha - min_alpha)`, chỉ giảm tốc (`<= 1.0`), không vượt tốc độ danh định.
- **`alpha_SAC` (nhiệt độ entropy của SAC):** `alpha_SAC = exp(log_alpha)` (`log_alpha in [-10, 2]`), điều khiển trọng số phạt entropy trong mục tiêu RL. Hai đại lượng này hoàn toàn khác nhau: `alpha_RL` điều khiển robot vật lý; `alpha_SAC` chỉ tồn tại trong hàm mất mát huấn luyện.
- **Kiến trúc mạng:** `RecurrentActor` nhận `63D` (`policy_obs 62D + prev_accepted_action 1D`) -> `Linear(63,64) -> LayerNorm -> SiLU -> GRU(64,64) -> MLP(64,64) -> (mean, log_std in [-5,2])`. `RecurrentTwinCritic` dùng **một GRU(64,64) dùng chung**, nhúng hành động qua `action_embed = Linear(1, 16) -> SiLU` (được bổ sung từ `v4` để sửa lỗi sập actor), nối thành `80D` rồi rẽ ra hai đầu `q1_head` và `q2_head`.
- **Hàm mất mát trên chuỗi replay (`burn_in = 4`, `seq_len = 16`, chuẩn hóa theo `denom = max(1, sum(train_mask))`):**
  - Mục tiêu Bellman: `y_t = r_t + gamma * (1 - terminated_t) * (min(Q1_targ, Q2_targ) - alpha_SAC * log_pi(a'_{t+1}))`, với `gamma = 0.99`, `tau = 0.005`.
  - Critic đánh giá trên **`requested_action`** (`a_t^req`), trong khi trạng thái hồi quy bước tiếp theo điều kiện hóa trên **`accepted_action`** (`a_t^acc`).
  - `L_critic = sum(((Q1 - y)² + (Q2 - y)²) * mask) / denom`; `L_actor = sum((alpha_SAC * log_pi - min(Q1, Q2)) * mask) / denom`; `L_alpha = sum(-log_alpha * (log_pi_det + H_targ) * mask) / denom`.

**(4) Governor dự báo rủi ro `B8` (`governor.py`) và Governor phản ứng `B1` (`governor_core.py`):**
- `B8` tạo tối đa `8` chuỗi ứng viên (`nominal`, `mild_slowdown`, `moderate_slowdown`, `slow_cruise`, `crawl`, `smooth_recovery`, `controlled_stop`, và `rl_proposal`), chiếu trước không làm thay đổi trạng thái live, khử trùng lặp chuỗi lệnh giống nhau, rồi rollout hàng loạt dùng **Common Random Numbers (CRN)** (`K = 32`, `H = 4` trong YAML).
- Chi phí bất ổn từng quỹ đạo `k`: `C^(k) = (1/H) * sum_{h=1..H} [1.0*(a_z/8)² + 0.6*(pitch_rate/1.5)² + 0.6*(roll_rate/1.5)² + 0.8*(e_y/0.10)² + 0.4*(load/1.0)² + 3.0*p_stall]`.
- **Acerbi-Tasche `CVaR_0.90` chính xác (có phần lẻ):** Với `m = K*(1 - 0.90) = 3.2`, `n_full = 3`, `f = 0.2`, `CVaR = (C_(32) + C_(31) + C_(30) + 0.2*C_(29)) / 3.2`.
- **Hàm chọn lệnh:** `J(c) = w_prog * sum_h max(0, v_bar_h)*dt + w_term * V_term - lambda_risk * CVaR - lambda_unc * peak_epistemic - lambda_action * mean_h(alpha_h - alpha_RL)² - lambda_smooth * (alpha_0 - alpha_prev)²` (trong runtime hiện tại `V_term = 0`). Chấp nhận nếu `CVaR <= max_cvar_cost`, `peak_epistemic <= 4.5`, và `max_h p_stall <= 0.75`; nếu không ứng viên nào đạt, fallback về `controlled_crawl` (`min_alpha`) hoặc `controlled_stop`.
- `B1` (`governor_core.py:143-232`) tính tỷ số kích hoạt `R = max(a_z_filt/1.5, body_rate/0.35, e_w/(0.06 + 0.10*a_targ))`; khi `R >= 1.0` chuyển máy trạng thái `CRUISE -> DELAY -> HOLD -> RECOVER`, hạ tốc về `target_scale = 0.70` với độ dốc `0.4/s` (kẹp trong `[0.55, 1.0]`).

**(5) Hàm Reward `NinoAIReward` (`reward.py:12-210`) và bảng trọng số thực tế:**

| Hạng tử reward | Công thức thực tế | `shared_075ms` (`w / scale`) | `randomized_075ms` (`w / scale`) | `q1_075ms` (`w / scale`) |
| --- | --- | --- | --- | --- |
| `progress` | `+w * (Delta_credit / L_route)` (chỉ cộng khi `abs(e_y) <= 0.20 m`) | `8.0 / 11.0` | `12.0 / 11.0` | `12.0 / 11.0` |
| `speed_tracking` | `-w * ((v_act - v_mission) / s)² * dt` | `0.35 / 0.12` | `0.15 / 0.18` | `0.15 / 0.18` |
| `cross_track` | `-w * (e_y / s)² * dt` | `0.25 / 0.08` | `1.40 / 0.06` | `1.40 / 0.06` |
| `heading` | `-w * (e_psi / s)² * dt` | `0.20 / 0.40` | `0.20 / 0.40` | `0.20 / 0.40` |
| `vertical_impact` | `-w * (a_z / s)² * dt` | `0.25 / 6.0` | `0.70 / 4.0` | `0.70 / 4.0` |
| `road_relative_pitch` | `-w * ((pitch - road_pitch) / s)² * dt` *(Gazebo: `road_pitch = 0`!)* | `0.15 / 0.20` | `0.15 / 0.20` | `0.15 / 0.20` |
| `pitch_rate` / `roll_rate` | `-w * (rate / s)² * dt` | `0.20 / 0.60` | `0.25 / 0.60` | `0.25 / 0.60` |
| `motor_load` / `cmd_rate` | `-w * (x / s)² * dt` | `0.10/1.0`, `0.05/0.40` | `0.10/1.0`, `0.05/0.40` | `0.10/1.0`, `0.05/0.40` |
| `intervention` | `-w * (1 - alpha_req)² * dt` | `0.15` | `0.15` | `0.15` |
| `stall` / `time` | `-p_stall * dt` (khi kẹt) / `-p_time * dt` | `1.50` / `0.05` | `2.50` / `0.05` | `2.50` / `0.05` |
| `terminal` | `+B_succ` khi đạt / `-P_fail` khi trượt | `+25.0 / -25.0` | `+45.0 / -45.0` | `+45.0 / -45.0` |

**(6) Projection (`recovery_v4_contract.py:121-179`), `SafetySupervisor` (`safety.py:36-159`), và Vòng PI hai bánh (`effort_drive.py:449-668`):**
   - `project_slowdown` cắt tốc độ và gia tốc từng bánh (`a_wheel * dt = 0.25 m/s` mỗi tick `10 Hz`) theo khoảng `[low, high]`, giữ nguyên `omega_acc = 2*half'/L` để việc giảm tốc không bẻ lệch quỹ đạo.
   - `SafetySupervisor` kiểm tra 12 điều kiện (E-stop, permission, fault, NaN/Inf, `step_dt <= 0.15 s`, tuổi cảm biến `<= 0.16 s`, nghiêng `<= 0.45 rad`, biên động học, bất định `<= 16.0`, độ trễ suy luận `<= 250 ms`, `history_ready`, kẹt bánh `>= 2.5 s`). Bất kỳ vi phạm nào đều buộc lệnh ra `(0.0, 0.0)` (`HOLD_BRAKE` nếu `|pitch| > 0.05 rad`, ngược lại `CONTROLLED_STOP`; chỉ `emergency_stop=True` mới trả về `EMERGENCY_STOP`).
   - `EffortDrive` chuyển `(v_acc, omega_acc)` sang `(omega_L_ref, omega_R_ref) = (v ± 0.5*L*omega)/r`, giới hạn `±15 rad/s`, ramp tốc độ mục tiêu nội bộ `12 rad/s²`, chạy PI (`k_p = 0.30`, `k_i = 0.10`, `I_lim = 4.0`) có chống bão hòa `conditional_v1` (`velocity_pi.py:6-16`), chặn mô-men vòng vận tốc ở `±2.0 N·m`, giới hạn tốc độ biến thiên mô-men `10.0 N·m/s`, và chặn trần phần cứng `±12.0 N·m`. Tần số vòng PI là **500 Hz** (`dt = 0.002 s`) ở các bộ `v1–v4` và **1000 Hz** (`dt = 0.001 s`) ở bộ `q1_shot1`.

### 0.5 Tiêu chí đạt/trượt, `terminated` vs `truncated`, dữ liệu lỗi và ảnh hưởng đến Replay/Bootstrap

- **Các nhãn `outcome` thực tế trong `gazebo_env.py:1503-1752`:** Chỉ có đúng 3 giá trị `"SUCCEEDED"`, `"FAILED"`, và `"TIME_LIMIT"`.
- **Tiêu chí đạt một lượt (`mission_pass`, `gazebo_env.py:752-756`):** Phải đồng thời thỏa 3 điều kiện: (1) `outcome == "SUCCEEDED"` (đến đích trong bán kính `0.25 m` và lệch góc `|yaw| <= 0.25 rad`), (2) `infeasibility_stop == False` (không bị `>= 12` bước safety hold liên tiếp ngoài warmup), và (3) `truth_ct_max_m <= 0.20 m` (sai lệch ngang thực tế ở tần số ~50 Hz không vượt `20 cm` ở bất kỳ thời điểm nào). Do đó một lượt có thể `outcome = "SUCCEEDED"` nhưng vẫn `mission_pass = False` nếu từng văng quá `20 cm` (ví dụ `B0` trên `S1` ở `fair_v1` hay `B0` ở `rand_v3`).
- **Ngưỡng dừng thất bại vật lý (`step_world`, `L1506-1514`):** `excessive_tilt` (`> 0.45 rad`), `corridor_departure` (`> 0.35 m`), `prolonged_stall` (`>= 2.5 s` khi `v_cmd >= 0.05 m/s` mà `max(|v_L|, |v_R|) < 0.02 m/s`), hoặc `safety_hold_abort` (`>= 12` bước không an toàn liên tiếp).
- **Ảnh hưởng lên `SequenceReplayBuffer` và Bellman bootstrap (`learning.py:669-670`):**
  - `SUCCEEDED`, `FAILED` vật lý, và `safety_hold_abort` đều gán `terminated = True, truncated = False` -> hệ số `(1 - terminated) = 0`, **ngắt bootstrap** tại trạng thái cuối.
  - `TIME_LIMIT` (hết `45 s` hoặc `90 s`) gán `terminated = False, truncated = True` -> hệ số `(1 - terminated) = 1`, **giữ bootstrap** để critic không đánh đồng hết giờ với tai nạn vật lý.
  - Khi phát hiện dấu thời gian trùng, đảo ngược, nhảy khoảng `> 0.15 s`, cảm biến quá cũ hoặc `NaN/Inf`, `CausalHistoryBuffer` tự xóa sạch bộ đệm (`ready = False`), đồng thời `NinoAIRuntime` xóa toàn bộ hidden state của encoder/actor GRU, đặt lại `ProjectionState()`, và ép `SafetySupervisor` phát `(0, 0)` cho đến khi tích đủ 5 khung liên tiếp hợp lệ (`warmup`).

### 0.6 Ví dụ số kiểm chứng từng bước (Action -> Tốc độ và Mô-men bánh xe)

Xét một tick điều khiển điển hình theo `gazebo_randomized_075ms.yaml` (`min_alpha = 0.72, max_alpha = 1.0, r = 0.0625 m, L = 0.34273666 m, dt = 0.10 s, v_wheel_max = 0.9375 m/s, a_wheel = 2.50 m/s²`) và `effort_drive_matched_075ms.yaml` (`500 Hz, dt_ctrl = 0.002 s, k_p = 0.30, k_i = 0.10, max_vel_torque = 2.0 N·m, max_effort_rate = 10.0 N·m/s`). Giả sử sau warmup, đầu vào tại bước `t` là `a_t = 0.20`, `(v_nom, omega_nom) = (0.75 m/s, 0.40 rad/s)`, và lệnh bước trước `u_prev = (0.72 m/s, 0.20 rad/s)`.

**Bước 1. Từ action `a_t` sang hệ số điều tốc `alpha_RL` và tốc độ yêu cầu (`learning.py:30-35`):**
- `alpha_RL = 0.72 + 0.5 * (0.20 + 1.0) * (1.0 - 0.72) = 0.72 + 0.168 = 0.888`.
- `v_req = 0.888 * 0.75 = 0.666 m/s`, `omega_req = 0.40 rad/s`.
- Đổi sang đầu vào của `project_slowdown` (`governor.py:135-138`): `slowdown = (1 - 0.888) * 0.75 = 0.084 m/s`, `proj_action = 2 * 0.084 / 0.80 - 1.0 = -0.79`.

**Bước 2. Chiếu ràng buộc `project_slowdown` (`recovery_v4_contract.py:149-179`):**
- `half = 0.40 * 0.34273666 / 2 = 0.068547 m/s`; `w_req = (0.681453, 0.818547) m/s`.
- Từ `u_prev = (0.72, 0.20)`: `half_prev = 0.034274 m/s`, `w_fin_prev = (0.685726, 0.754274) m/s`. Bước slew tối đa `delta_max = 2.50 * 0.10 = 0.25 m/s`; chênh lệch lớn nhất `0.064274 <= 0.25` nên `baseline = w_req`, `common = 0.75 m/s`.
- Biên khả thi: `low = max(0.068547, -0.05, 0.504274, 0.435726) = 0.504274 m/s`; `high = min(0.75, 0.80, 0.868953, 1.004274, 0.935726) = 0.75 m/s`.
- Vì `0.504274 <= 0.666 <= 0.75`, lệnh sau projection giữ nguyên **`(v_acc, omega_acc) = (0.666 m/s, 0.40 rad/s)`**, tương ứng vận tốc tuyến tính hai bánh `(0.597453, 0.734547) m/s`.

**Bước 3. Cổng an toàn `SafetySupervisor` (`safety.py:91-142`):**
- Kiểm tra `0 <= 0.666 <= 0.80`, `abs(0.40) <= 1.50`, và `0.666 + 0.068547 = 0.734547 <= 0.9375`. Với cảm biến tươi và hợp lệ -> `SafetyAction.ALLOW`, gửi `/cmd_vel = (0.666, 0.40)`.

**Bước 4. Động học ngược và tick PI 500 Hz đầu tiên trong `effort_drive.py`:**
- Tốc độ góc mục tiêu hai bánh (`1/r = 16`): **`omega_L_ref = 9.5592 rad/s`**, **`omega_R_ref = 11.7528 rad/s`** (nằm trong `±15 rad/s`).
- Nếu hai bánh đang bám ổn định `u_prev` ở `(10.9716, 12.0684) rad/s` với `I_0 = 0, tau_prev = 0`, bộ ramp nội bộ (`12.0 rad/s² * 0.002 s = 0.024 rad/s/tick`) dịch mục tiêu xuống `(10.9476, 12.0444) rad/s`, tạo sai số `e_L = e_R = -0.024 rad/s`.
- PI `conditional_v1`: `I_1 = -0.000048 rad`, **`tau_PI = 0.30*(-0.024) + 0.10*(-0.000048) = -0.0072048 N·m`** cho mỗi bánh. Vì `abs(-0.0072048) <= 0.02 N·m/tick` (`10 N·m/s * 0.002 s`), mô-men xuất xuống bánh là **`(-0.0072048, -0.0072048) N·m`** (chưa chạm giới hạn slew). *(Ghi chú: nếu sai số đột ngột bằng toàn phần `(-1.4124, -0.3156) rad/s` do trượt bánh, PI tính `(-0.4240, -0.0947) N·m` và bộ giới hạn slew cắt về `(-0.02, -0.02) N·m` ở tick đầu.)*

### 0.7 Đối chiếu sai lệch giữa tài liệu (`docs/ninoai/*.md`) và mã nguồn/cấu hình thực tế

| Tài liệu (`docs/ninoai/*.md`) | Nội dung ghi trong tài liệu | Giá trị thực tế trong code / YAML `[đối chiếu code]` | Nguồn kiểm chứng |
| --- | --- | --- | --- |
| `NINOAI_ARCHITECTURE.md:27-31` | Dùng buffer 3 thang thời gian + tái sử dụng `recovery_v5_contract` | `gazebo_trainer.py` chỉ dùng 1 vòng `GRUTemporalEncoder` (`multi_timescale=False`), `export_npz.py` từ chối `MultiTimescaleEncoder`, và `recovery_v5_contract` không hề được import | `history.py:159`, `export_npz.py:411`, `runtime.py:15` |
| `NINOAI_ARCHITECTURE.md:37-41,69` | Đặt `NinoWorld` trước SAC 1 lần; ghi "twin-critic GRUs" | Ở `B8`, `NinoWorldEnsemble` chạy **2 lần** (probe 1 bước trước SAC + rollout sau SAC). `RecurrentTwinCritic` chỉ có **1 GRU dùng chung** cho 2 đầu Q | `runtime.py:690-792`, `learning.py:225-245` |
| `NINOAI_ARCHITECTURE.md:66-67` | Phạt bất định trung bình `mean(sigma_epi)`; `K=32..64` | `governor.py` phạt **`peak_epistemic_uncertainty`** (`max_h`); mọi YAML Gazebo đặt `H=4, K=32` (khác mặc định code `5, 64`) | `governor.py:499-500`, `gazebo_*.yaml:23-24` |
| `NINOAI_ARCHITECTURE.md:72` | Dùng `road_pitch_rad` để không phạt leo dốc | `gazebo_env.py:1526-1545` **không truyền** `road_pitch_rad` vào reward hay runtime -> mặc định `0.0`, nên độ nghiêng dốc vẫn bị phạt trong Gazebo | `gazebo_env.py:1526-1545`, `reward.py:94-96` |
| `OBSERVATION_AND_ACTION_CONTRACTS.md:10,45` | Chỉ nêu vector 18D; `alpha_RL in [0.25, 1.0]` | Đầu vào thực của `RecurrentSAC` là **`62D`** (`policy_obs` + `1D` `prev_action` = `63D`); `min_alpha` thực tế là `0.60` (`shared`), `0.72` (`randomized`), `0.82` (`q1`) | `runtime.py:309,435-464`, `gazebo_*.yaml:9` |
| `SIM_TO_REAL_AND_SAFETY.md:14-20` | Gọi hành động `SAFE_FALLBACK`; `stall_window=1.2s`, `max_epi=1.5`, `max_inf=50ms`, `max_sensor_age=0.05s` | Enum thực chỉ có `{ALLOW, CONTROLLED_STOP, HOLD_BRAKE, EMERGENCY_STOP}`; YAML Gazebo nới ngưỡng thành `stall_window=2.5s`, `max_epi=16.0`, `max_inf=250ms`, `max_sensor_age=0.12–0.16s` | `contracts.py:408-412`, `gazebo_*.yaml:12-19` |
| `NINOAI_ARCHITECTURE.md:4` | "zero ROS runtime dependency" | Lõi suy luận `runtime.py` không import `rclpy`, nhưng lớp chạy Gazebo `gazebo_env.py` phụ thuộc ROS2/`rclpy` và Gazebo Harmonic | `gazebo_env.py:1050-1150` |

---

## 1. Bảng Nguồn, Định danh Contract và Xác minh Thực thi

### 1.1 Sổ cái toàn bộ campaign đã ghi nhận (`[tính lại từ artifact]`)

Mọi chiến dịch đều chạy trên máy chủ Linux (`HEAD = 51ba56471049e2323015813427021bd3945da66a`, CPU 1 luồng khi export/inference, GPU driver bị lỗi 804 nên huấn luyện hoàn toàn trên `device="cpu"`). Tổng cộng **6 mốc `contract_sha256` khác nhau trên Gazebo** (cộng thêm `1` mốc cho software fixture = `7` mốc tổng) xuất hiện trong thư mục `runs/`; do đó **không được gộp số liệu chéo qua các mốc contract khác nhau**. Lưu ý thêm: `contract_sha256` chỉ băm phần `envelope`, nên `rand_v3` và `rand_v4` dùng chung `e4c13f653039` nhưng vẫn khác hệ số `NominalPathFollower` (`2.6/2.2/0.18` -> `3.2/2.6/0.24`), trọng số reward và siêu tham số SAC (`init_alpha`, `target_entropy`).

| Run ID | Loại / Engine | Mốc thời gian (UTC) | `contract_sha256` (12 ký tự) | Cấu hình chính | Collect (train / val) | Train RL (ep / env_steps / upd) | Dyna (`--pretrain-sac`) | `best_step` (ep) | Governor thắng | Trạng thái |
| --- | --- | --- | :---: | --- | :---: | :---: | :---: | :---: | --- | --- |
| `ninoai_gazebo_v1` | Train Gazebo 500 Hz | `2026-12-05T07:24Z` | `c58702282a5e` | Static, cũ | 24 (18/6), 5,375 bước | 20 / 9,000 / 1,056 (`0/20` đạt) | Có (`96` pretrain upd; `16` Dyna ep trong RAM, không ghi vào `replay_npz`) | `528` (ep 9, `pass=0%`) | Chưa chạy | Lỗi cấu hình sớm (`safety_hold` ~58%) |
| `ninoai_gazebo_shot2` | Train Gazebo 500 Hz | `2026-12-05T16:00Z` | `e783b38a2070` | Static, trung gian | Tái dùng `v1` | 20 / 4,111 / 1,056 (`13/20` đạt) | Có (`96` pretrain upd; không ghi vào `replay_npz`) | `864` (ep 16) | Chưa chạy | Hoàn tất train, thay bằng `shot3` |
| `ninoai_gazebo_shot3` | Train Gazebo 500 Hz | `2026-12-05T16:56Z` | `9b358a9bf5eb` | `shared_075ms` (`α≥0.60`, `B8`) | Tái dùng `v1` | 20 / 3,634 / 1,056 (`20/20` đạt) | Có (`96` pretrain upd; không ghi vào `replay_npz`) | `1008` (ep 19) | `conservative` (`α_floor=0.65`) | Hoàn tất đủ 5 stage (`fair_v1`) |
| `ninoai_gazebo_shot3_v2_eval` | Calibrate/Export 500 Hz | `2026-12-06T12:08Z` | `9b358a9bf5eb` | Hiệu chuẩn lại `shot3` sau bản vá `ImuParityTracker` | — | 0 (tái dùng `shot3`) | — | Dùng `shot3` (`1008`) | `conservative` | Hoàn tất calibrate + export (`fair_v2`) |
| `ninoai_randomized_v1` | WM Gazebo 500 Hz | `2026-12-06T14:43Z` | `3d71459b21e7` | Rand (chưa sửa LPF nhân quả) | 36 (24/12), 7,413 bước | 0 (dừng ở WM, CF `37.5%`) | — | — | — | Bỏ vì WM không đạt (`RMSE 4.14`) |
| `ninoai_randomized_v2` | Train Gazebo 500 Hz | `2026-12-06T16:09Z` | `3d71459b21e7` | Rand sau bản vá LPF 5 Hz (`max_yaw=1.20`, `B8`) | 36 (24/12), 7,539 bước | 36 / 6,742 / 912 (`34/36` đạt) | Có (`48` pretrain upd; không ghi vào `replay_npz`) | `912` (ep 36) | `smooth` | Hoàn tất + 81 lượt `quality_eval` |
| `ninoai_randomized_v3` | Train Gazebo 500 Hz | `2026-12-07T04:27Z` | `e4c13f653039` | `randomized_075ms` (`α≥0.72`, `B4`) | Tái dùng `v2` | 40 / 8,005 / 1,344 (`39/40` đạt) | Có (`64` pretrain upd; không ghi vào `replay_npz`) | `1024` (ep 30) | `rl_shield` | Hoàn tất + 81 lượt `quality_eval` (actor phẳng) |
| `ninoai_randomized_v4` | Train Gazebo 500 Hz | `2026-12-07T06:52Z` | `e4c13f653039` | `randomized_075ms` (`init_α=0.05`, `action_embed`, `kp=3.2`, `B4`) | Tái dùng `v2` | 40 / 8,283 / 1,560 (`39/40` đạt) | Không (`step_ep1 = 0`, `0` Dyna) | `1400` (ep 36) | `smooth` | Hoàn tất + 81 lượt `quality_eval` (trước `gov-crn-dedup`) |
| `ninoai_q1_shot1` | Train Gazebo **1000 Hz** | `2026-12-07T12:12Z` *(đang mở)* | `ad6a80db1870` | `q1_075ms` (`α≥0.82`, `dl=90s`, `B4`) | 32 (20/12), 6,431 bước | 40 / 8,025 / 1,560 (`40/40` đạt, resume từ ep 12) | Không (`step_ep1 = 0`, `0` Dyna) | **`None` (lỗi resume!)** | **Bị hủy giữa chừng (censored)** | Mở: xong `train_rl`, chưa xong `calibrate`/`eval` |
| `ninoai_q1_wm_tune` | WM offline 1000 Hz | `2026-12-07T09:20Z` | `ad6a80db1870` | Thử nghiệm WM 60 epoch (`seed=7`) trên archive `q1_shot1` | Tái dùng `q1_shot1` | 0 (WM `RMSE 0.744`, CF `64.6%`) | — | — | — | Không chọn (CF thấp hơn 40 epoch `68.8%`) |
| `ninoai_fair_benchmark_v1` | Frozen Gazebo 500 Hz | `2026-12-05T17:39Z` | `9b358a9bf5eb` | `B0/B1/B4/B8` × (3 ID + 4 OOD) × 3 seeds (`100..102`) | — | 84/84 lượt (84 checkpoint JSON) | — | Dùng `shot3` | `conservative` | Đầy đủ, không có lượt `unknown` |
| `ninoai_fair_benchmark_v2` | Frozen Gazebo 500 Hz | `2026-12-06T13:02Z` | `9b358a9bf5eb` | Giống `v1`, sau bản vá `mission_pass` + cắt cửa sổ `ImuParityTracker` (`11:57Z`) | — | 84/84 lượt (84 checkpoint JSON) | — | Dùng `shot3_v2_eval` | `conservative` | Đầy đủ, không có lượt `unknown` |
| `ninoai_ablation_receipt.json` | Software Fixture | `2026-12-04` | `dc73d841...` *(fixture)* | `ClosedLoopTerrainFixture`, `calibrated_to_gazebo=False` | 48 train / 15 val | 16 ep (`240` bước SAC), 50 lượt frozen (`5 arms × 10 unseen`) | 0 | Cuối train | Mặc định fixture | Tách riêng hoàn toàn khỏi Gazebo |

### 1.2 Kiểm định chất lượng nguồn (QC) và danh mục artifact thiếu

- **Đối chiếu World Model (`[tính lại từ artifact]`):** `shot3` có `val_1step_rmse = 2.011`, `cf_rank_acc = 58.3%`; sau khi sửa bộ lọc LPF nhân quả từ `rand_v2` trở đi, `val_1step_rmse` giảm gần 3 lần xuống `0.694–0.696` (`rand_v2..v4`) và `cf_rank_acc` đạt `77.1%` (`37/48` cặp ở `rand_v4`, `coverage_90 = 95.3%/93.7%`). Bản `q1_shot1` (`1000 Hz`, `min_alpha = 0.82`) đạt `val_1step_rmse = 0.761`, `cf_rank_acc = 68.8%` (`33/48`).
- **Phát hiện lỗi thật khi kiểm toán `ninoai_q1_shot1` (`[tính lại từ artifact]`):** Dù `40/40` lượt huấn luyện đều đạt và cả 7 nhóm bản đồ đều có `n >= 2` lượt (`rand_pothole: 2`, `pothole_2cm: 3`, `rand_ramp: 3`, `ramp_7cm: 4`, `long_hall: 5`, `rand_cables: 8`, `rand_mixed: 15`), cột `window_ready` trong `runs/ninoai_q1_shot1/train_rl/convergence_history.csv` bằng `0` ở cả `40/40` dòng và `best_step = None`! Nguyên nhân trực tiếp: job bị `TimeoutError` ở lượt 12 và resume chạy `28` lượt cuối (`episodes_ran_this_call = 28`), trong khi `BestConvergenceTracker` không nạp lại lịch sử 12 lượt đầu (nơi có 1 trong 2 lượt `rand_pothole`), làm `rand_pothole` chỉ còn `1` lượt trong cửa sổ và không bao giờ kích hoạt lưu `best_model/model.pt`.
- **Đối chiếu số liệu báo cáo repo vs tính lại từ CSV:** Toàn bộ bảng `NinoAI-B0/B1/B4/B8` trong `runs/ninoai_fair_benchmark_v1/FAIR_BENCHMARK_REPORT.md`, `runs/ninoai_fair_benchmark_v2/FAIR_BENCHMARK_REPORT.md`, và `runs/ninoai_randomized_v4/quality_eval/QUALITY_REPORT.md` khớp `100%` (sai lệch `<= 0.01`) với kết quả tính lại trực tiếp từ `ninoai_episodes.csv` và `ninoai_quality_episodes.csv`.
- **Artifact còn thiếu cần bổ sung (`[chưa có dữ liệu]`):**
  1. `runs/ninoai_q1_shot1/calibrate/calibrated_governor.json`, `export/export_report.json`, và `q1_benchmark/ninoai_q1_episodes.csv` (chưa hoàn tất đánh giá đóng băng cho bản 1000 Hz).
  2. Arm `B1` (`ReactiveGovernor`) chưa được chạy trong `runs/ninoai_randomized_v{2,3,4}/quality_eval/` (chỉ có `B0`, `B4`, `B8`).
  3. Các file `training_summary.json` không lưu trường `seed` huấn luyện và cờ `pretrain_sac` / `wm_finetune_every` (phải suy luận từ `replay_episodes.npz` và `world_model_finetune_meta.json`).
  4. Chưa có phép đo trực tiếp trên phần cứng Raspberry Pi 5 (mọi độ trễ `20.26–23.25 ms` đều đo trên CPU x86_64 máy chủ).

---

## 2. Chẩn đoán Quá trình Huấn luyện Recurrent SAC

![Biểu đồ tiến trình huấn luyện Recurrent SAC theo bước cập nhật và số episode](figures/fig2_training_curves_all_runs.png)

### 2.1 Tổng hợp huấn luyện theo khối bước (`[tính lại từ artifact]`)

| Campaign | Khối Episode | Bước cập nhật | Đạt / Tổng | Return TB | CT RMSE (cm) | Az RMS (m/s²) | α_RL TB ± std | α_SAC cuối | Q_mean cuối | Actor loss | Critic loss |
| --- | :---: | :---: | :---: | ---: | ---: | ---: | :---: | ---: | ---: | ---: | ---: |
| `ninoai_gazebo_shot3` | ep 1..5 | 144..336 | 5/5 | -29.8 | 4.88 | 4.14 | 0.981 ± 0.014 | 0.9034 | 0.25 | -0.89 | 42.73 |
| `ninoai_gazebo_shot3` | ep 6..10 | 384..576 | 5/5 | -11.9 | 3.95 | 3.62 | 0.982 ± 0.019 | 0.8405 | 0.59 | -1.16 | 23.92 |
| `ninoai_gazebo_shot3` | ep 11..15 | 624..816 | 5/5 | -24.1 | 4.47 | 3.58 | 0.982 ± 0.009 | 0.7822 | -0.01 | -0.38 | 54.41 |
| `ninoai_gazebo_shot3` | ep 16..20 | 864..1056 | 5/5 | -4.4 | 3.33 | 2.51 | 0.977 ± 0.018 | 0.7281 | 0.02 | -0.40 | 89.01 |
| `ninoai_randomized_v2` | ep 1..9 | 72..264 | 9/9 | -3.6 | 4.11 | 2.48 | 0.991 ± 0.004 | 0.9229 | 0.19 | -0.73 | 0.72 |
| `ninoai_randomized_v2` | ep 10..18 | 288..480 | 8/9 | -23.2 | 4.26 | 3.90 | 0.989 ± 0.005 | 0.8647 | 0.39 | -0.99 | 0.78 |
| `ninoai_randomized_v2` | ep 19..27 | 504..696 | 9/9 | -53.6 | 5.15 | 5.86 | 0.987 ± 0.006 | 0.8104 | 0.48 | -1.07 | 2.83 |
| `ninoai_randomized_v2` | ep 28..36 | 720..912 | 8/9 | -62.1 | 5.56 | 4.56 | 0.991 ± 0.006 | 0.7594 | 1.01 | -1.69 | 4.59 |
| `ninoai_randomized_v3` | ep 1..10 | 96..384 | 10/10 | 0.6 | 3.00 | 2.57 | 0.864 ± 0.004 | 0.8243 | 0.36 | -0.94 | 4.35 |
| `ninoai_randomized_v3` | ep 11..20 | 416..704 | 9/10 | -21.9 | 4.19 | 2.69 | 0.865 ± 0.006 | 0.7022 | 0.88 | -1.43 | 1.99 |
| `ninoai_randomized_v3` | ep 21..30 | 736..1024 | 10/10 | -35.1 | 4.09 | 4.17 | 0.862 ± 0.005 | 0.5983 | 0.85 | -1.31 | 1.89 |
| `ninoai_randomized_v3` | ep 31..40 | 1056..1344 | 10/10 | -48.7 | 3.97 | 4.95 | 0.862 ± 0.005 | 0.5097 | 1.11 | -1.57 | 4.72 |
| `ninoai_randomized_v4` | ep 1..10 | 0..360 | 9/10 | -13.0 | 2.84 | 2.65 | 0.883 ± 0.047 | 0.0250 | 0.22 | -0.18 | 1.19 |
| `ninoai_randomized_v4` | ep 11..20 | 400..760 | 10/10 | -5.5 | 3.43 | 2.72 | 0.878 ± 0.063 | 0.0107 | -0.42 | 0.47 | 1.10 |
| `ninoai_randomized_v4` | ep 21..30 | 800..1160 | 10/10 | -68.6 | 3.57 | 4.54 | 0.801 ± 0.044 | 0.0076 | -1.72 | 1.52 | 10.16 |
| `ninoai_randomized_v4` | ep 31..40 | 1200..1560 | 10/10 | -63.1 | 3.04 | 4.56 | 0.891 ± 0.036 | 0.0092 | -0.77 | 0.66 | 12.93 |
| `ninoai_q1_shot1` | ep 1..10 | 0..360 | 10/10 | -8.0 | 2.92 | 3.00 | 0.903 ± 0.036 | 0.0179 | -1.00 | 0.86 | 8.87 |
| `ninoai_q1_shot1` | ep 11..20 | 400..760 | 10/10 | -20.3 | 3.23 | 3.41 | 0.924 ± 0.029 | 0.0122 | -1.62 | 1.57 | 11.93 |
| `ninoai_q1_shot1` | ep 21..30 | 800..1160 | 10/10 | -65.0 | 3.68 | 4.45 | 0.876 ± 0.007 | 0.0150 | -2.43 | 2.30 | 6.25 |
| `ninoai_q1_shot1` | ep 31..40 | 1200..1560 | 10/10 | -36.7 | 3.10 | 4.04 | 0.914 ± 0.017 | 0.0275 | -2.95 | 2.76 | 9.37 |

### 2.2 Chẩn đoán 3 vấn đề cốt lõi từ reward, loss, Q, `alpha_SAC` và hành động

1. **Lỗi sập policy thành hằng số (`shot3`, `rand_v2`, `rand_v3`) và cách `rand_v4` khắc phục:**
   - Trong `rand_v2` và `rand_v3`, tham số mặc định `init_alpha = 1.0`, `target_entropy = -1.0` giữ nhiệt độ `alpha_SAC` ở mức cao (`0.51–0.92` sau `912–1,344` bước). Cùng lúc đó, hành động 1 chiều nối thẳng vào vector ẩn `64D` của critic bị loãng gradient, khiến actor sập về giá trị giữa dải hành động: trong đánh giá đóng băng `rand_v3`, `B4` xuất **`requested_alpha_mean = 0.8635 ± 0.0000`** trên mọi địa hình (biên độ bằng `0`!).
   - Ở `rand_v4`, sau khi hạ `init_alpha = 0.05`, `target_entropy = -0.5` và thêm lớp `action_embed` (`1 -> 16D`) vào `RecurrentTwinCritic`, `alpha_SAC` hạ nhanh về `0.0092`, `q_mean` phân hóa theo độ khó, và `requested_alpha` dao động thực chất theo địa hình (`std = 0.059` lúc train, **`std = 0.0634`** lúc frozen trên `[0.789, 0.987]`: chạy nhanh `0.973` trên `ramp_7cm` và tự hạ ga về `0.835–0.855` trên `S3` và `S1`).
2. **Mâu thuẫn phân công tín dụng (credit assignment) giữa hành động SAC đề xuất và tốc độ được Governor/Supervisor duyệt:**
   - Khi huấn luyện ở chế độ `B8` (`shot3`, `rand_v2`), `PredictiveReferenceGovernor` ghi đè đề xuất của SAC trên **`95%–99%` số bước** (đẩy `speed_scale` lên `0.97–0.99`), trong khi critic của SAC lại cập nhật `Q(s_t, a_t^requested)` cho hành động đã bị từ chối! Điều này khiến mạng SAC trong `shot3` và `rand_v2` gần như không học được mối liên hệ thật giữa hành động của nó và phản hồi vật lý. Chuyển sang huấn luyện trực tiếp ở chế độ `B4` (`rand_v3`, `rand_v4`, `q1_shot1`) loại bỏ hoàn toàn độ lệch này (`governor_intervened_pct = 0%`).
3. **Vì sao không chọn checkpoint chỉ dựa vào `ep_reward` khi huấn luyện:**
   - Ở `rand_v4`, reward ở khối 3–4 giảm từ `-5.5` xuống `-68.6` không phải vì policy tệ đi, mà vì lịch học ngẫu nhiên (`curriculum`) tăng dần từ `easy` (ep 1–10) sang `hard` (ep 21–40) có nhiều dây cáp hơn làm tăng phạt `az_rms` bình phương. Quyết định về checkpoint **bắt buộc** dựa trên kết quả nhiệm vụ với **policy đóng băng** (Mục 3).

---

## 3. So sánh các Lượt chạy Policy Đóng băng (`B0`, `B1`, `B4`, `B8`)

### 3.1 Kiểm tra điều kiện công bằng (`benchmark-checklist`)

- **Tính đồng nhất trong từng suite:** Trong mỗi suite frozen (`fair_v1`, `fair_v2`, `rand_v2`, `rand_v3`, `rand_v4`), tất cả các arm chạy cùng `contract_sha256`, cùng file SDF/URDF, cùng điều kiện reset, cùng hàm chấm `compute_episode_metrics`, chế độ `deterministic=True`, và bộ đếm optimizer bất biến (`0` cập nhật khi eval).
- **Cách tính `CT RMSE` và `duration_s`:** Mỗi lượt tính `truth_ct_rmse_cm` theo trọng số thời gian từng bước (`step_dts_s`) trên toàn bộ khung đo của lượt đó; bảng tổng hợp lấy **trung bình cân bằng theo lượt** (mỗi lượt trọng số bằng nhau, không cân bằng theo số frame). `Thời gian đạt (s)` chỉ tính trên các lượt `mission_pass == True` để tránh sai lệch từ các lượt trượt sớm (ví dụ `S4` trượt ở `3.7 s`). Các lượt trượt vẫn được giữ lại khi báo cáo `CT RMSE` và `Az RMS` toàn tập kèm chú thích rõ mẫu số.
- **Ba yếu tố gây nhiễu bắt buộc công bố:**
  1. **Tải CPU máy chủ (`load avg ≈ 18–20` từ 6 tiến trình Gazebo ngoài phạm vi) và mốc thời gian bản vá `gov-crn-dedup`:** Làm `B8` (có rollout MC `5 × 32 × 4`) chạm trần `max_inference_ms = 250 ms` và kích hoạt `safety_hold > 0` trên `5/21` lượt (`fair_v1`), `9/21` lượt (`fair_v2`), và **`12/27` lượt (`rand_v4`)**, trong khi `B0` và `B4` có `0/27` lượt bị safety hold. Lưu ý mốc thời gian: bộ `rand_v4/quality_eval` (`07:45Z`) chạy **trước** bản vá khử trùng lặp CRN `gov-crn-dedup` (`08:19Z`), còn `rand_v4/export_report.json` (`20.26 ms` TB / `29.63 ms` max, `08:11Z`) đo sau tối ưu; toàn bộ 81 lượt `rand_v4` chưa được chạy lại hậu `gov-crn-dedup`.
  2. **Bất đối xứng `min_alpha_floor` ở `fair_v1`/`fair_v2`:** `B4` dùng sàn `0.60`, trong khi `B8` (`conservative` preset) nâng sàn ứng viên lên `0.65`.
  3. **Cỡ mẫu nhỏ:** Mỗi layout tĩnh chỉ có `n = 3` seed (`100, 101, 102`) và mỗi layout ngẫu nhiên chưa thấy chỉ có `n = 1` seed (`9001..9006`). Vì vậy mọi kết luận ở mức từng layout phải đọc bằng số đếm và khoảng `[min–max]`; kiểm định Wilcoxon chỉ mang tính định hướng khi gộp theo nhóm (`n = 6, 9, 12`).

![Biểu đồ cột chồng tỷ lệ đạt trượt chưa xác định trên toàn bộ các bộ đánh giá policy đóng băng](figures/fig1_stacked_outcomes_frozen.png)

### 3.2 Tổng hợp kiểm định ghép cặp (`B4/B8 vs B0/B1`) trên cả 5 suite Gazebo (`[tính lại từ artifact]`)

| Suite frozen | Tập | So sánh | n cặp | Đạt (Ứng viên vs Nền) | CT RMSE (cm) | ΔCT (cm) | Thắng CT | Wilcoxon p (CT) | Az RMS (m/s²) | ΔAz (m/s²) | Thắng Az | Wilcoxon p (Az) |
| --- | :---: | :---: | ---: | :---: | :---: | ---: | :---: | ---: | :---: | ---: | :---: | ---: |
| `fair_v1` | ID | **B4 vs B0** | 9 | 9/9 vs 9/9 | 2.47 vs 3.98 | -1.51 | 7/9 | 0.0391 | 2.61 vs 2.34 | +0.27 | 4/9 | 0.7344 |
| `fair_v1` | ID | **B4 vs B1** | 9 | 9/9 vs 8/9 | 2.47 vs 2.87 | -0.40 | 6/9 | 0.3008 | 2.61 vs 2.53 | +0.08 | 6/9 | 0.9102 |
| `fair_v1` | ID | **B8 vs B0** | 9 | 7/9 vs 9/9 | 3.10 vs 3.98 | -0.88 | 7/9 | 0.0742 | 2.75 vs 2.34 | +0.41 | 6/9 | 0.9102 |
| `fair_v1` | ID | **B8 vs B1** | 9 | 7/9 vs 8/9 | 3.10 vs 2.87 | +0.23 | 5/9 | 0.8203 | 2.75 vs 2.53 | +0.22 | 4/9 | 0.6523 |
| `fair_v1` | OOD | **B4 vs B0** | 12 | 7/12 vs 6/12 | 7.01 vs 7.85 | -0.83 | 6/12 | 0.6772 | 2.63 vs 3.39 | -0.76 | 7/12 | 0.4238 |
| `fair_v1` | OOD | **B4 vs B1** | 12 | 7/12 vs 5/12 | 7.01 vs 8.33 | -1.31 | 8/12 | 0.1514 | 2.63 vs 2.36 | +0.27 | 4/12 | 0.5186 |
| `fair_v1` | OOD | **B8 vs B0** | 12 | 7/12 vs 6/12 | 7.31 vs 7.85 | -0.53 | 6/12 | 0.7334 | 2.98 vs 3.39 | -0.41 | 5/12 | 0.7910 |
| `fair_v1` | OOD | **B8 vs B1** | 12 | 7/12 vs 5/12 | 7.31 vs 8.33 | -1.02 | 8/12 | 0.2334 | 2.98 vs 2.36 | +0.62 | 5/12 | 0.5693 |
| `fair_v2` | ID | **B4 vs B0** | 9 | 9/9 vs 9/9 | 2.66 vs 3.71 | -1.05 | 7/9 | 0.0977 | 2.93 vs 3.82 | -0.90 | 6/9 | 0.3594 |
| `fair_v2` | ID | **B4 vs B1** | 9 | 9/9 vs 8/9 | 2.66 vs 2.54 | +0.11 | 5/9 | 0.9102 | 2.93 vs 1.88 | +1.04 | 2/9 | 0.1289 |
| `fair_v2` | ID | **B8 vs B0** | 9 | 9/9 vs 9/9 | 3.41 vs 3.71 | -0.30 | 5/9 | 0.6523 | 2.98 vs 3.82 | -0.85 | 6/9 | 0.3008 |
| `fair_v2` | ID | **B8 vs B1** | 9 | 9/9 vs 8/9 | 3.41 vs 2.54 | +0.87 | 4/9 | 0.1641 | 2.98 vs 1.88 | +1.09 | 1/9 | 0.0117 |
| `fair_v2` | OOD | **B4 vs B0** | 12 | 6/12 vs 8/12 | 7.94 vs 7.25 | +0.69 | 4/12 | 0.3804 | 2.59 vs 4.45 | -1.86 | 10/12 | 0.0122 |
| `fair_v2` | OOD | **B4 vs B1** | 12 | 6/12 vs 7/12 | 7.94 vs 7.88 | +0.06 | 6/12 | 1.0000 | 2.59 vs 3.95 | -1.36 | 8/12 | 0.1763 |
| `fair_v2` | OOD | **B8 vs B0** | 12 | 5/12 vs 8/12 | 6.81 vs 7.25 | -0.44 | 4/12 | 0.6772 | 3.07 vs 4.45 | -1.38 | 9/12 | 0.0640 |
| `fair_v2` | OOD | **B8 vs B1** | 12 | 5/12 vs 7/12 | 6.81 vs 7.88 | -1.06 | 6/12 | 0.6772 | 3.07 vs 3.95 | -0.87 | 6/12 | 0.4697 |
| `rand_v2` | ID | **B4 vs B0** | 9 | 9/9 vs 8/9 | 2.53 vs 3.61 | -1.07 | 7/9 | 0.1289 | 3.02 vs 3.69 | -0.67 | 6/9 | 0.6523 |
| `rand_v2` | ID | **B8 vs B0** | 9 | 9/9 vs 8/9 | 3.60 vs 3.61 | -0.00 | 4/9 | 1.0000 | 2.56 vs 3.69 | -1.14 | 7/9 | 0.1641 |
| `rand_v2` | Rand | **B4 vs B0** | 6 | 4/6 vs 4/6 | 8.46 vs 8.00 | +0.46 | 4/6 | 1.0000 | 2.50 vs 4.76 | -2.26 | 4/6 | 0.1562 |
| `rand_v2` | Rand | **B8 vs B0** | 6 | 4/6 vs 4/6 | 9.41 vs 8.00 | +1.41 | 2/6 | 0.5625 | 3.41 vs 4.76 | -1.34 | 5/6 | 0.3125 |
| `rand_v2` | OOD | **B4 vs B0** | 12 | 5/12 vs 6/12 | 4.89 vs 7.15 | -2.26 | 9/12 | 0.1514 | 3.22 vs 4.42 | -1.20 | 7/12 | 0.2036 |
| `rand_v2` | OOD | **B8 vs B0** | 12 | 4/12 vs 6/12 | 8.44 vs 7.15 | +1.29 | 3/12 | 0.0342 | 3.49 vs 4.42 | -0.93 | 7/12 | 0.3013 |
| `rand_v3` | ID | **B4 vs B0** | 9 | 9/9 vs 8/9 | 2.52 vs 3.75 | -1.23 | 6/9 | 0.1641 | 2.88 vs 3.40 | -0.52 | 6/9 | 0.4258 |
| `rand_v3` | ID | **B8 vs B0** | 9 | 9/9 vs 8/9 | 2.38 vs 3.75 | -1.36 | 9/9 | 0.0039 | 4.01 vs 3.40 | +0.61 | 5/9 | 0.8203 |
| `rand_v3` | Rand | **B4 vs B0** | 6 | 6/6 vs 6/6 | 4.58 vs 5.18 | -0.60 | 3/6 | 0.4375 | 4.56 vs 3.37 | +1.19 | 2/6 | 0.5625 |
| `rand_v3` | Rand | **B8 vs B0** | 6 | 6/6 vs 6/6 | 4.70 vs 5.18 | -0.48 | 5/6 | 0.1562 | 3.07 vs 3.37 | -0.30 | 4/6 | 0.8438 |
| `rand_v3` | OOD | **B4 vs B0** | 12 | 7/12 vs 6/12 | 7.00 vs 7.23 | -0.22 | 6/12 | 1.0000 | 3.47 vs 3.75 | -0.28 | 5/12 | 1.0000 |
| `rand_v3` | OOD | **B8 vs B0** | 12 | 6/12 vs 6/12 | 5.17 vs 7.23 | -2.06 | 8/12 | 0.2661 | 3.50 vs 3.75 | -0.24 | 5/12 | 0.8501 |
| `rand_v4` | ID | **B4 vs B0** | 9 | 9/9 vs 9/9 | 2.33 vs 2.87 | -0.53 | 5/9 | 0.2500 | 3.30 vs 2.85 | +0.45 | 4/9 | 0.3594 |
| `rand_v4` | ID | **B8 vs B0** | 9 | 9/9 vs 9/9 | 2.90 vs 2.87 | +0.04 | 4/9 | 0.6523 | 3.38 vs 2.85 | +0.53 | 2/9 | 0.2500 |
| `rand_v4` | Rand | **B4 vs B0** | 6 | 6/6 vs 6/6 | 3.71 vs 4.78 | -1.06 | 6/6 | 0.0312 | 4.98 vs 4.33 | +0.65 | 3/6 | 0.6875 |
| `rand_v4` | Rand | **B8 vs B0** | 6 | 6/6 vs 6/6 | 4.34 vs 4.78 | -0.43 | 4/6 | 0.3125 | 4.11 vs 4.33 | -0.23 | 2/6 | 0.6875 |
| `rand_v4` | OOD | **B4 vs B0** | 12 | 5/12 vs 9/12 | 7.05 vs 6.61 | +0.44 | 2/12 | 0.1514 | 3.51 vs 3.61 | -0.09 | 6/12 | 0.9097 |
| `rand_v4` | OOD | **B8 vs B0** | 12 | 7/12 vs 9/12 | 7.77 vs 6.61 | +1.16 | 3/12 | 0.0640 | 4.77 vs 3.61 | +1.16 | 4/12 | 0.1294 |

![So sánh định lượng CT RMSE và Az RMS theo từng lượt trên hai bộ đánh giá chính](figures/fig3_frozen_ct_az_pareto.png)

### 3.3 Bảng chi tiết theo từng layout — `ninoai_fair_benchmark_v2` (`B0/B1/B4/B8`, `n = 84`, `contract 9b358a9bf5eb`)

| Tập | Layout | Arm | Đạt / Trượt / Chưa XĐ (n) | CT RMSE (cm) TB [min–max] | CT Max (cm) TB | Az RMS (m/s²) TB [min–max] | Thời gian đạt (s) | α đề xuất / Speed scale | Gov % | Hold % |
| --- | --- | :---: | :---: | :---: | ---: | :---: | :---: | :---: | ---: | ---: |
| ID | `long_hall` | **B0** | 3 / 0 / 0 (3) | 6.94 [5.84–7.56] | 16.60 | 8.02 [5.85–9.47] | 21.1 [20.8–21.7] | 1.000 / 1.000 | 0.0% | 0.0% |
| ID | `long_hall` | **B1** | 3 / 0 / 0 (3) | 4.58 [2.98–7.05] | 10.88 | 4.29 [2.72–6.38] | 23.8 [23.1–24.2] | 0.826 / 0.825 | 71.4% | 0.0% |
| ID | `long_hall` | **B4** | 3 / 0 / 0 (3) | 4.81 [4.49–5.09] | 12.22 | 4.97 [4.04–6.08] | 25.2 [24.3–26.8] | 0.782 / 0.782 | 0.0% | 0.0% |
| ID | `long_hall` | **B8** | 3 / 0 / 0 (3) | 5.55 [4.30–6.97] | 13.44 | 5.51 [4.56–6.04] | 22.1 [21.7–22.4] | 0.863 / 0.865 | 92.7% | 0.0% |
| ID | `pothole_2cm` | **B0** | 3 / 0 / 0 (3) | 3.52 [3.17–3.91] | 8.03 | 1.45 [0.97–1.77] | 16.3 [16.3–16.4] | 1.000 / 1.000 | 0.0% | 0.0% |
| ID | `pothole_2cm` | **B1** | 2 / 1 / 0 (3) | 1.24 [0.00–2.26] | 3.10 | 0.83 [0.01–1.74] | 18.9 [18.8–19.0] | 0.579 / 0.578 | 54.8% | 0.0% |
| ID | `pothole_2cm` | **B4** | 3 / 0 / 0 (3) | 1.49 [1.28–1.75] | 3.88 | 1.12 [0.88–1.37] | 19.5 [19.0–19.7] | 0.801 / 0.801 | 0.0% | 0.0% |
| ID | `pothole_2cm` | **B8** | 3 / 0 / 0 (3) | 3.50 [3.30–3.68] | 8.72 | 1.83 [0.88–2.81] | 16.6 [16.3–17.1] | 0.934 / 0.926 | 90.9% | 0.6% |
| ID | `ramp_7cm` | **B0** | 3 / 0 / 0 (3) | 0.67 [0.22–1.52] | 1.86 | 2.01 [1.07–3.84] | 16.4 [16.4–16.4] | 1.000 / 1.000 | 0.0% | 0.0% |
| ID | `ramp_7cm` | **B1** | 3 / 0 / 0 (3) | 1.81 [1.59–2.10] | 4.10 | 0.53 [0.47–0.62] | 18.2 [17.7–18.6] | 0.872 / 0.872 | 58.6% | 0.0% |
| ID | `ramp_7cm` | **B4** | 3 / 0 / 0 (3) | 1.67 [1.39–2.09] | 4.06 | 2.69 [2.43–3.14] | 20.0 [19.7–20.4] | 0.799 / 0.799 | 0.0% | 0.0% |
| ID | `ramp_7cm` | **B8** | 3 / 0 / 0 (3) | 1.19 [0.91–1.46] | 2.69 | 1.60 [0.80–3.00] | 16.5 [16.2–16.9] | 0.938 / 0.932 | 92.7% | 0.4% |
| OOD | `S1_payload_heavy_asym` | **B0** | 2 / 1 / 0 (3) | 9.44 [7.11–13.37] | 24.49 | 6.34 [4.43–7.38] | 21.8 [21.7–21.8] | 1.000 / 1.000 | 0.0% | 0.0% |
| OOD | `S1_payload_heavy_asym` | **B1** | 3 / 0 / 0 (3) | 6.23 [5.61–6.86] | 17.00 | 5.87 [4.13–8.28] | 23.1 [22.4–24.2] | 0.880 / 0.879 | 52.2% | 0.0% |
| OOD | `S1_payload_heavy_asym` | **B4** | 3 / 0 / 0 (3) | 4.92 [4.68–5.30] | 12.02 | 3.99 [3.45–4.62] | 25.4 [23.9–26.8] | 0.780 / 0.780 | 0.0% | 0.0% |
| OOD | `S1_payload_heavy_asym` | **B8** | 2 / 1 / 0 (3) | 7.12 [6.82–7.35] | 22.76 | 4.56 [3.01–6.58] | 23.2 [23.2–23.3] | 0.840 / 0.838 | 92.5% | 0.2% |
| OOD | `S2_slippery_ramp` | **B0** | 3 / 0 / 0 (3) | 0.91 [0.77–1.06] | 2.01 | 1.60 [0.79–2.07] | 16.4 [16.4–16.5] | 1.000 / 1.000 | 0.0% | 0.0% |
| OOD | `S2_slippery_ramp` | **B1** | 3 / 0 / 0 (3) | 1.76 [0.73–2.40] | 4.40 | 0.84 [0.48–1.54] | 18.7 [18.1–19.2] | 0.866 / 0.866 | 60.3% | 0.0% |
| OOD | `S2_slippery_ramp` | **B4** | 3 / 0 / 0 (3) | 1.81 [0.76–2.44] | 4.63 | 1.45 [0.49–2.27] | 20.3 [19.9–21.2] | 0.799 / 0.799 | 0.0% | 0.0% |
| OOD | `S2_slippery_ramp` | **B8** | 3 / 0 / 0 (3) | 0.86 [0.50–1.09] | 1.93 | 1.32 [1.02–1.88] | 16.6 [16.4–16.8] | 0.935 / 0.936 | 91.4% | 0.0% |
| OOD | `S3_unseen_cables_ood` | **B0** | 3 / 0 / 0 (3) | 6.72 [6.15–7.24] | 14.50 | 7.76 [6.71–8.46] | 21.5 [20.6–22.2] | 1.000 / 1.000 | 0.0% | 0.0% |
| OOD | `S3_unseen_cables_ood` | **B1** | 1 / 2 / 0 (3) | 8.39 [6.33–12.18] | 28.78 | 8.38 [7.78–9.24] | 22.0 [22.0–22.0] | 0.884 / 0.883 | 48.7% | 0.0% |
| OOD | `S3_unseen_cables_ood` | **B4** | 0 / 3 / 0 (3) | 10.35 [9.93–10.98] | 36.25 | 4.24 [2.48–7.52] | — | 0.772 / 0.772 | 0.0% | 0.0% |
| OOD | `S3_unseen_cables_ood` | **B8** | 0 / 3 / 0 (3) | 9.06 [7.34–11.35] | 35.31 | 5.71 [1.46–9.54] | — | 0.846 / 0.843 | 93.3% | 0.2% |
| OOD | `S4_combined_extreme` | **B0** | 0 / 3 / 0 (3) | 11.94 [11.49–12.21] | 36.45 | 2.11 [0.93–2.76] | — | 1.000 / 1.000 | 0.0% | 0.0% |
| OOD | `S4_combined_extreme` | **B1** | 0 / 3 / 0 (3) | 15.12 [14.35–15.97] | 36.34 | 0.70 [0.33–1.22] | — | 0.809 / 0.806 | 77.4% | 0.0% |
| OOD | `S4_combined_extreme` | **B4** | 0 / 3 / 0 (3) | 14.68 [13.01–17.66] | 36.30 | 0.67 [0.61–0.80] | — | 0.764 / 0.763 | 0.0% | 0.0% |
| OOD | `S4_combined_extreme` | **B8** | 0 / 3 / 0 (3) | 10.20 [2.90–14.44] | 26.57 | 0.70 [0.32–1.15] | — | 0.869 / 0.845 | 89.8% | 1.1% |

### 3.4 Bảng chi tiết theo từng layout — `ninoai_randomized_v4/quality_eval` (`B0/B4/B8`, `n = 81`, `contract e4c13f653039`)

| Tập | Layout | Arm | Đạt / Trượt / Chưa XĐ (n) | CT RMSE (cm) TB [min–max] | CT Max (cm) TB | Az RMS (m/s²) TB [min–max] | Thời gian đạt (s) | α đề xuất / Speed scale | Gov % | Hold % |
| --- | --- | :---: | :---: | :---: | ---: | :---: | :---: | :---: | ---: | ---: |
| ID | `long_hall` | **B0** | 3 / 0 / 0 (3) | 5.79 [4.94–6.75] | 13.86 | 5.72 [4.77–6.73] | 21.1 [20.8–21.5] | 1.000 / 1.000 | 0.0% | 0.0% |
| ID | `long_hall` | **B4** | 3 / 0 / 0 (3) | 4.08 [3.72–4.69] | 9.41 | 6.01 [4.20–7.86] | 22.9 [22.6–23.2] | 0.867 / 0.867 | 0.0% | 0.0% |
| ID | `long_hall` | **B8** | 3 / 0 / 0 (3) | 5.15 [4.92–5.51] | 12.87 | 5.54 [4.72–6.91] | 20.6 [20.3–21.1] | 0.977 / 0.969 | 96.0% | 0.5% |
| ID | `pothole_2cm` | **B0** | 3 / 0 / 0 (3) | 2.39 [2.02–2.94] | 5.85 | 1.45 [1.31–1.52] | 16.3 [16.2–16.3] | 1.000 / 1.000 | 0.0% | 0.0% |
| ID | `pothole_2cm` | **B4** | 3 / 0 / 0 (3) | 2.51 [2.28–2.66] | 5.63 | 1.07 [0.89–1.17] | 16.1 [15.7–16.4] | 0.977 / 0.978 | 0.0% | 0.0% |
| ID | `pothole_2cm` | **B8** | 3 / 0 / 0 (3) | 2.78 [2.47–3.01] | 6.24 | 1.61 [1.26–2.00] | 16.1 [15.8–16.4] | 0.990 / 0.975 | 96.5% | 0.8% |
| ID | `ramp_7cm` | **B0** | 3 / 0 / 0 (3) | 0.42 [0.17–0.60] | 0.82 | 1.37 [0.71–2.54] | 16.5 [16.4–16.6] | 1.000 / 1.000 | 0.0% | 0.0% |
| ID | `ramp_7cm` | **B4** | 3 / 0 / 0 (3) | 0.41 [0.23–0.76] | 0.77 | 2.82 [1.68–3.71] | 16.4 [15.7–17.7] | 0.973 / 0.974 | 0.0% | 0.0% |
| ID | `ramp_7cm` | **B8** | 3 / 0 / 0 (3) | 0.78 [0.58–1.00] | 1.92 | 2.99 [0.89–4.92] | 16.4 [15.9–16.9] | 0.984 / 0.975 | 96.3% | 0.6% |
| Rand | `rand_cables_hard_s9006` | **B0** | 1 / 0 / 0 (1) | 7.13 [7.13–7.13] | 17.72 | 4.96 [4.96–4.96] | 30.5 [30.5–30.5] | 1.000 / 1.000 | 0.0% | 0.0% |
| Rand | `rand_cables_hard_s9006` | **B4** | 1 / 0 / 0 (1) | 5.25 [5.25–5.25] | 13.74 | 7.86 [7.86–7.86] | 33.6 [33.6–33.6] | 0.880 / 0.880 | 0.0% | 0.0% |
| Rand | `rand_cables_hard_s9006` | **B8** | 1 / 0 / 0 (1) | 6.95 [6.95–6.95] | 15.42 | 6.21 [6.21–6.21] | 30.3 [30.3–30.3] | 0.985 / 0.972 | 96.7% | 0.7% |
| Rand | `rand_mixed_easy_s9001` | **B0** | 1 / 0 / 0 (1) | 4.06 [4.06–4.06] | 9.58 | 6.78 [6.78–6.78] | 17.6 [17.6–17.6] | 1.000 / 1.000 | 0.0% | 0.0% |
| Rand | `rand_mixed_easy_s9001` | **B4** | 1 / 0 / 0 (1) | 3.62 [3.62–3.62] | 8.68 | 4.78 [4.78–4.78] | 18.5 [18.5–18.5] | 0.932 / 0.933 | 0.0% | 0.0% |
| Rand | `rand_mixed_easy_s9001` | **B8** | 1 / 0 / 0 (1) | 2.99 [2.99–2.99] | 7.98 | 2.92 [2.92–2.92] | 17.8 [17.8–17.8] | 0.982 / 0.970 | 96.6% | 0.6% |
| Rand | `rand_mixed_hard_s9004` | **B0** | 1 / 0 / 0 (1) | 4.61 [4.61–4.61] | 9.70 | 3.26 [3.26–3.26] | 18.3 [18.3–18.3] | 1.000 / 1.000 | 0.0% | 0.0% |
| Rand | `rand_mixed_hard_s9004` | **B4** | 1 / 0 / 0 (1) | 2.89 [2.89–2.89] | 7.34 | 4.36 [4.36–4.36] | 19.7 [19.7–19.7] | 0.908 / 0.909 | 0.0% | 0.0% |
| Rand | `rand_mixed_hard_s9004` | **B8** | 1 / 0 / 0 (1) | 3.42 [3.42–3.42] | 7.66 | 2.98 [2.98–2.98] | 18.0 [18.0–18.0] | 0.985 / 0.987 | 96.7% | 0.0% |
| Rand | `rand_mixed_hard_s9005` | **B0** | 1 / 0 / 0 (1) | 3.81 [3.81–3.81] | 9.57 | 3.81 [3.81–3.81] | 21.6 [21.6–21.6] | 1.000 / 1.000 | 0.0% | 0.0% |
| Rand | `rand_mixed_hard_s9005` | **B4** | 1 / 0 / 0 (1) | 3.58 [3.58–3.58] | 9.52 | 3.12 [3.12–3.12] | 23.0 [23.0–23.0] | 0.921 / 0.922 | 0.0% | 0.0% |
| Rand | `rand_mixed_hard_s9005` | **B8** | 1 / 0 / 0 (1) | 4.53 [4.53–4.53] | 13.23 | 4.20 [4.20–4.20] | 21.8 [21.8–21.8] | 0.987 / 0.979 | 97.2% | 0.5% |
| Rand | `rand_mixed_medium_s9002` | **B0** | 1 / 0 / 0 (1) | 3.91 [3.91–3.91] | 7.94 | 3.89 [3.89–3.89] | 19.8 [19.8–19.8] | 1.000 / 1.000 | 0.0% | 0.0% |
| Rand | `rand_mixed_medium_s9002` | **B4** | 1 / 0 / 0 (1) | 3.53 [3.53–3.53] | 7.79 | 8.49 [8.49–8.49] | 20.6 [20.6–20.6] | 0.904 / 0.904 | 0.0% | 0.0% |
| Rand | `rand_mixed_medium_s9002` | **B8** | 1 / 0 / 0 (1) | 4.20 [4.20–4.20] | 10.16 | 4.84 [4.84–4.84] | 19.8 [19.8–19.8] | 0.977 / 0.979 | 96.0% | 0.0% |
| Rand | `rand_mixed_medium_s9003` | **B0** | 1 / 0 / 0 (1) | 5.13 [5.13–5.13] | 13.70 | 3.31 [3.31–3.31] | 19.2 [19.2–19.2] | 1.000 / 1.000 | 0.0% | 0.0% |
| Rand | `rand_mixed_medium_s9003` | **B4** | 1 / 0 / 0 (1) | 3.42 [3.42–3.42] | 10.56 | 1.28 [1.28–1.28] | 19.2 [19.2–19.2] | 0.936 / 0.937 | 0.0% | 0.0% |
| Rand | `rand_mixed_medium_s9003` | **B8** | 1 / 0 / 0 (1) | 3.97 [3.97–3.97] | 9.91 | 3.50 [3.50–3.50] | 19.2 [19.2–19.2] | 0.986 / 0.988 | 95.8% | 0.0% |
| OOD | `S1_payload_heavy_asym` | **B0** | 3 / 0 / 0 (3) | 6.85 [6.47–7.60] | 15.25 | 5.73 [5.16–6.45] | 21.6 [21.4–21.8] | 1.000 / 1.000 | 0.0% | 0.0% |
| OOD | `S1_payload_heavy_asym` | **B4** | 1 / 2 / 0 (3) | 8.97 [4.19–12.18] | 27.70 | 3.95 [1.57–6.01] | 23.4 [23.4–23.4] | 0.855 / 0.855 | 0.0% | 0.0% |
| OOD | `S1_payload_heavy_asym` | **B8** | 2 / 1 / 0 (3) | 7.30 [4.28–10.69] | 21.48 | 5.27 [1.74–8.38] | 21.1 [20.8–21.5] | 0.966 / 0.955 | 95.3% | 1.0% |
| OOD | `S2_slippery_ramp` | **B0** | 3 / 0 / 0 (3) | 0.51 [0.25–0.89] | 1.30 | 0.91 [0.78–1.14] | 16.3 [15.9–16.5] | 1.000 / 1.000 | 0.0% | 0.0% |
| OOD | `S2_slippery_ramp` | **B4** | 3 / 0 / 0 (3) | 0.97 [0.69–1.38] | 2.52 | 1.09 [0.66–1.87] | 16.3 [15.8–16.6] | 0.975 / 0.976 | 0.0% | 0.0% |
| OOD | `S2_slippery_ramp` | **B8** | 3 / 0 / 0 (3) | 0.61 [0.44–0.78] | 1.16 | 4.62 [3.19–5.63] | 16.0 [16.0–16.1] | 0.986 / 0.987 | 96.5% | 0.0% |
| OOD | `S3_unseen_cables_ood` | **B0** | 3 / 0 / 0 (3) | 6.37 [5.85–7.37] | 13.03 | 7.04 [6.42–7.93] | 21.2 [21.1–21.2] | 1.000 / 1.000 | 0.0% | 0.0% |
| OOD | `S3_unseen_cables_ood` | **B4** | 1 / 2 / 0 (3) | 8.48 [6.11–10.73] | 29.27 | 5.85 [2.80–7.63] | 23.8 [23.8–23.8] | 0.835 / 0.835 | 0.0% | 0.0% |
| OOD | `S3_unseen_cables_ood` | **B8** | 2 / 1 / 0 (3) | 8.77 [6.95–11.28] | 23.01 | 8.07 [6.89–9.58] | 21.4 [20.9–21.9] | 0.963 / 0.955 | 98.1% | 0.5% |
| OOD | `S4_combined_extreme` | **B0** | 0 / 3 / 0 (3) | 12.72 [12.24–13.04] | 35.85 | 0.74 [0.71–0.77] | — | 1.000 / 1.000 | 0.0% | 0.0% |
| OOD | `S4_combined_extreme` | **B4** | 0 / 3 / 0 (3) | 9.78 [0.41–14.51] | 25.00 | 3.16 [2.24–3.74] | — | 0.856 / 0.856 | 0.0% | 0.0% |
| OOD | `S4_combined_extreme` | **B8** | 0 / 3 / 0 (3) | 14.40 [13.98–15.19] | 35.64 | 1.09 [0.59–1.87] | — | 0.891 / 0.892 | 99.1% | 0.0% |

![Chẩn đoán hành động yêu cầu, tốc độ chấp nhận, tỷ lệ can thiệp governor và safety hold](figures/fig4_action_gov_safety_diagnostics.png)

### 3.5 Sổ cái các lượt trượt và lượt dính Safety Hold quan trọng (`[tính lại từ artifact]`)

**A. Trong `ninoai_fair_benchmark_v2` (`n = 84` lượt, liệt kê mọi lượt trượt hoặc có `safety_hold > 0`):**

| Arm | Tập | Layout | Seed | Outcome | Pass | Quãng đường (m) | CT RMSE (cm) | CT Max (cm) | Az RMS (m/s²) | Thời gian (s) | α / Speed scale | Gov % | Hold % | Nhận định lỗi |
| :---: | :---: | --- | ---: | --- | :---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: | ---: | --- |
| **B0** | OOD | `S1_payload_heavy_asym` | 102 | `FAILED` | Trượt | 7.83 | 13.37 | 38.13 | 7.22 | 16.1 | 1.000 / 1.000 | 0.0% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B0** | OOD | `S4_combined_extreme` | 100 | `FAILED` | Trượt | 0.90 | 12.21 | 38.08 | 0.93 | 3.7 | 1.000 / 1.000 | 0.0% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B0** | OOD | `S4_combined_extreme` | 101 | `FAILED` | Trượt | 0.89 | 11.49 | 35.12 | 2.65 | 3.5 | 1.000 / 1.000 | 0.0% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B0** | OOD | `S4_combined_extreme` | 102 | `FAILED` | Trượt | 0.90 | 12.12 | 36.14 | 2.76 | 3.7 | 1.000 / 1.000 | 0.0% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B1** | ID | `pothole_2cm` | 102 | `TIME_LIMIT` | Trượt | -0.00 | 0.00 | 0.00 | 0.01 | 45.0 | 0.029 / 0.027 | 1.6% | 0.0% | Hết hạn 45s (mất đà/giữ phanh) |
| **B1** | OOD | `S3_unseen_cables_ood` | 101 | `SUCCEEDED` | Trượt | 10.77 | 12.18 | 31.82 | 7.78 | 23.5 | 0.922 / 0.921 | 32.3% | 0.0% | Tới đích nhưng lệch >20cm (31.8cm) |
| **B1** | OOD | `S3_unseen_cables_ood` | 102 | `FAILED` | Trượt | 9.26 | 6.66 | 38.30 | 8.12 | 22.1 | 0.829 / 0.828 | 71.0% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B1** | OOD | `S4_combined_extreme` | 100 | `FAILED` | Trượt | 0.71 | 14.35 | 36.68 | 0.53 | 5.8 | 0.799 / 0.796 | 81.0% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B1** | OOD | `S4_combined_extreme` | 101 | `FAILED` | Trượt | 0.70 | 15.04 | 36.08 | 0.33 | 6.0 | 0.811 / 0.808 | 76.7% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B1** | OOD | `S4_combined_extreme` | 102 | `FAILED` | Trượt | 0.71 | 15.97 | 36.26 | 1.22 | 5.1 | 0.818 / 0.814 | 74.5% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B4** | OOD | `S3_unseen_cables_ood` | 100 | `FAILED` | Trượt | 3.28 | 10.98 | 36.86 | 2.73 | 9.0 | 0.770 / 0.770 | 0.0% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B4** | OOD | `S3_unseen_cables_ood` | 101 | `FAILED` | Trượt | 3.29 | 10.16 | 36.51 | 2.48 | 8.9 | 0.774 / 0.774 | 0.0% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B4** | OOD | `S3_unseen_cables_ood` | 102 | `FAILED` | Trượt | 3.28 | 9.93 | 35.36 | 7.52 | 8.9 | 0.773 / 0.772 | 0.0% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B4** | OOD | `S4_combined_extreme` | 100 | `FAILED` | Trượt | 0.70 | 17.66 | 35.63 | 0.61 | 5.4 | 0.763 / 0.762 | 0.0% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B4** | OOD | `S4_combined_extreme` | 101 | `FAILED` | Trượt | 0.91 | 13.36 | 37.51 | 0.62 | 4.2 | 0.764 / 0.763 | 0.0% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B4** | OOD | `S4_combined_extreme` | 102 | `FAILED` | Trượt | 0.89 | 13.01 | 35.75 | 0.80 | 4.3 | 0.765 / 0.764 | 0.0% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B8** | ID | `ramp_7cm` | 100 | `SUCCEEDED` | Đạt | 10.76 | 1.46 | 2.98 | 0.99 | 16.3 | 0.945 / 0.939 | 90.8% | 0.6% | Safety hold 0.6% bước |
| **B8** | ID | `ramp_7cm` | 102 | `SUCCEEDED` | Đạt | 10.77 | 0.91 | 2.35 | 3.00 | 16.9 | 0.924 / 0.912 | 94.1% | 0.6% | Safety hold 0.6% bước |
| **B8** | ID | `pothole_2cm` | 100 | `SUCCEEDED` | Đạt | 10.77 | 3.51 | 9.03 | 2.81 | 16.5 | 0.946 / 0.941 | 93.3% | 0.6% | Safety hold 0.6% bước |
| **B8** | ID | `pothole_2cm` | 102 | `SUCCEEDED` | Đạt | 10.76 | 3.68 | 8.00 | 0.88 | 17.1 | 0.916 / 0.896 | 92.4% | 1.2% | Safety hold 1.2% bước |
| **B8** | OOD | `S1_payload_heavy_asym` | 100 | `FAILED` | Trượt | 7.55 | 7.35 | 37.26 | 4.10 | 18.3 | 0.842 / 0.831 | 91.3% | 0.5% | Vượt biên hành lang 35cm (corridor_departure); Safety hold 0.5% bước |
| **B8** | OOD | `S3_unseen_cables_ood` | 100 | `FAILED` | Trượt | 9.22 | 7.34 | 35.36 | 9.54 | 21.5 | 0.828 / 0.824 | 94.9% | 0.5% | Vượt biên hành lang 35cm (corridor_departure); Safety hold 0.5% bước |
| **B8** | OOD | `S3_unseen_cables_ood` | 101 | `FAILED` | Trượt | 7.93 | 8.49 | 35.43 | 6.13 | 38.1 | 0.874 / 0.867 | 89.8% | 0.3% | Vượt biên hành lang 35cm (corridor_departure); Safety hold 0.3% bước |
| **B8** | OOD | `S3_unseen_cables_ood` | 102 | `FAILED` | Trượt | 2.09 | 11.35 | 35.14 | 1.46 | 6.3 | 0.836 / 0.839 | 95.2% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B8** | OOD | `S4_combined_extreme` | 100 | `FAILED` | Trượt | 0.91 | 14.44 | 37.28 | 0.63 | 3.4 | 0.860 / 0.859 | 91.2% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B8** | OOD | `S4_combined_extreme` | 101 | `FAILED` | Trượt | 0.90 | 13.26 | 36.82 | 1.15 | 3.6 | 0.871 / 0.810 | 86.1% | 2.8% | Vượt biên hành lang 35cm (corridor_departure); Safety hold 2.8% bước |
| **B8** | OOD | `S4_combined_extreme` | 102 | `TIME_LIMIT` | Trượt | 1.02 | 2.90 | 5.62 | 0.32 | 45.0 | 0.875 / 0.866 | 92.0% | 0.4% | Hết hạn 45s (mất đà/giữ phanh); Safety hold 0.4% bước |

**B. Trong `ninoai_randomized_v4/quality_eval` (`n = 81` lượt, liệt kê mọi lượt trượt hoặc có `safety_hold > 0`):**

| Arm | Tập | Layout | Seed | Outcome | Pass | Quãng đường (m) | CT RMSE (cm) | CT Max (cm) | Az RMS (m/s²) | Thời gian (s) | α / Speed scale | Gov % | Hold % | Nhận định lỗi |
| :---: | :---: | --- | ---: | --- | :---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: | ---: | --- |
| **B0** | OOD | `S4_combined_extreme` | 100 | `FAILED` | Trượt | 0.89 | 12.24 | 35.29 | 0.77 | 3.9 | 1.000 / 1.000 | 0.0% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B0** | OOD | `S4_combined_extreme` | 101 | `FAILED` | Trượt | 0.90 | 13.04 | 36.98 | 0.71 | 3.9 | 1.000 / 1.000 | 0.0% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B0** | OOD | `S4_combined_extreme` | 102 | `FAILED` | Trượt | 0.90 | 12.87 | 35.29 | 0.74 | 3.8 | 1.000 / 1.000 | 0.0% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B4** | OOD | `S1_payload_heavy_asym` | 100 | `SUCCEEDED` | Trượt | 10.80 | 12.18 | 34.47 | 6.01 | 24.1 | 0.858 / 0.858 | 0.0% | 0.0% | Tới đích nhưng lệch >20cm (34.5cm) |
| **B4** | OOD | `S1_payload_heavy_asym` | 102 | `FAILED` | Trượt | 1.72 | 10.53 | 39.72 | 1.57 | 5.7 | 0.848 / 0.849 | 0.0% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B4** | OOD | `S3_unseen_cables_ood` | 100 | `FAILED` | Trượt | 7.25 | 8.61 | 37.00 | 7.63 | 17.4 | 0.833 / 0.833 | 0.0% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B4** | OOD | `S3_unseen_cables_ood` | 101 | `FAILED` | Trượt | 3.29 | 10.73 | 35.70 | 2.80 | 9.0 | 0.822 / 0.823 | 0.0% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B4** | OOD | `S4_combined_extreme` | 100 | `FAILED` | Trượt | 0.90 | 14.43 | 36.96 | 3.50 | 4.6 | 0.789 / 0.790 | 0.0% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B4** | OOD | `S4_combined_extreme` | 101 | `TIME_LIMIT` | Trượt | 1.01 | 0.41 | 2.82 | 2.24 | 45.0 | 0.978 / 0.978 | 0.0% | 0.0% | Hết hạn 45s (mất đà/giữ phanh) |
| **B4** | OOD | `S4_combined_extreme` | 102 | `FAILED` | Trượt | 0.90 | 14.51 | 35.22 | 3.74 | 4.0 | 0.800 / 0.801 | 0.0% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B8** | ID | `long_hall` | 101 | `SUCCEEDED` | Đạt | 10.75 | 5.04 | 11.59 | 6.91 | 21.1 | 0.974 / 0.947 | 95.3% | 1.4% | Safety hold 1.4% bước |
| **B8** | ID | `ramp_7cm` | 101 | `SUCCEEDED` | Đạt | 10.77 | 1.00 | 3.00 | 4.92 | 16.3 | 0.989 / 0.970 | 95.7% | 1.2% | Safety hold 1.2% bước |
| **B8** | ID | `ramp_7cm` | 102 | `SUCCEEDED` | Đạt | 10.77 | 0.75 | 1.78 | 3.15 | 16.9 | 0.976 / 0.966 | 96.4% | 0.6% | Safety hold 0.6% bước |
| **B8** | ID | `pothole_2cm` | 100 | `SUCCEEDED` | Đạt | 10.76 | 3.01 | 5.73 | 2.00 | 16.1 | 0.993 / 0.969 | 96.3% | 1.2% | Safety hold 1.2% bước |
| **B8** | ID | `pothole_2cm` | 102 | `SUCCEEDED` | Đạt | 10.77 | 2.47 | 6.37 | 1.55 | 16.4 | 0.989 / 0.966 | 96.3% | 1.2% | Safety hold 1.2% bước |
| **B8** | Rand | `rand_mixed_easy_s9001` | 9001 | `SUCCEEDED` | Đạt | 10.76 | 2.99 | 7.98 | 2.92 | 17.8 | 0.982 / 0.970 | 96.6% | 0.6% | Safety hold 0.6% bước |
| **B8** | Rand | `rand_mixed_hard_s9005` | 9005 | `SUCCEEDED` | Đạt | 10.75 | 4.53 | 13.23 | 4.20 | 21.8 | 0.987 / 0.979 | 97.2% | 0.5% | Safety hold 0.5% bước |
| **B8** | Rand | `rand_cables_hard_s9006` | 9006 | `SUCCEEDED` | Đạt | 10.76 | 6.95 | 15.42 | 6.21 | 30.3 | 0.985 / 0.972 | 96.7% | 0.7% | Safety hold 0.7% bước |
| **B8** | OOD | `S1_payload_heavy_asym` | 100 | `FAILED` | Trượt | 1.67 | 10.69 | 36.41 | 1.74 | 4.6 | 0.948 / 0.931 | 93.5% | 2.2% | Vượt biên hành lang 35cm (corridor_departure); Safety hold 2.2% bước |
| **B8** | OOD | `S1_payload_heavy_asym` | 101 | `SUCCEEDED` | Đạt | 10.76 | 4.28 | 12.68 | 5.69 | 21.5 | 0.977 / 0.958 | 95.3% | 0.9% | Safety hold 0.9% bước |
| **B8** | OOD | `S3_unseen_cables_ood` | 100 | `SUCCEEDED` | Đạt | 10.77 | 6.95 | 15.30 | 6.89 | 20.9 | 0.974 / 0.966 | 96.7% | 0.5% | Safety hold 0.5% bước |
| **B8** | OOD | `S3_unseen_cables_ood` | 101 | `SUCCEEDED` | Đạt | 10.78 | 8.08 | 18.14 | 9.58 | 21.9 | 0.968 / 0.950 | 97.7% | 0.9% | Safety hold 0.9% bước |
| **B8** | OOD | `S3_unseen_cables_ood` | 102 | `FAILED` | Trượt | 3.27 | 11.28 | 35.59 | 7.74 | 8.0 | 0.946 / 0.949 | 100.0% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B8** | OOD | `S4_combined_extreme` | 100 | `FAILED` | Trượt | 0.90 | 13.98 | 36.36 | 0.82 | 3.7 | 0.885 / 0.884 | 100.0% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B8** | OOD | `S4_combined_extreme` | 101 | `FAILED` | Trượt | 0.89 | 15.19 | 35.08 | 1.87 | 3.4 | 0.915 / 0.921 | 100.0% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |
| **B8** | OOD | `S4_combined_extreme` | 102 | `FAILED` | Trượt | 0.90 | 14.02 | 35.48 | 0.59 | 3.8 | 0.873 / 0.871 | 97.4% | 0.0% | Vượt biên hành lang 35cm (corridor_departure) |

### 3.6 Kết quả Software Fixture (Báo riêng, không gộp vào Gazebo)

Nguồn: `/home/tuanmac/.gemini/antigravity/brain/76d8f951-6e76-4b75-86d3-b08ba2a40e29/scratch/ninoai_ablation_receipt.json` (`seed = 7`, `calibrated_to_gazebo = False`, `10` kịch bản held-out chưa thấy, `0` can thiệp `SafetySupervisor`) `[tính lại từ artifact]`:

| Arm | Mô tả | Đạt / Trượt / Hết giờ (n=10) | Quãng đường TB (m) | Kẹt bánh TB (s) | Peak abs(a_z) (m/s²) | RMS a_z (m/s²) | CT RMSE (mm) | Gov % | Fallback % | Return TB |
| :---: | --- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **B0** | Follower cổ điển | 8 / 2 / 0 (10) | 3.809 | 0.00 | 2.988 | 0.724 | 58.4 | 0.0% | 0.0% | -2.45 |
| **B1** | Governor phản ứng (`governor_core`) | 9 / 1 / 0 (10) | 3.868 | 0.00 | 2.619 | 0.612 | 54.8 | 21.1% | 0.0% | -2.42 |
| **B4** | Recurrent SAC (16 ep train) | 9 / 0 / 1 (10) | 3.988 | 0.00 | 1.121 | 0.259 | 25.0 | 0.0% | 0.0% | -19.35 |
| **B6** | Governor dự báo không RL | 6 / 4 / 0 (10) | 2.838 | 0.48 | 1.039 | 0.183 | 11.4 | 74.2% | 9.5% | -17.80 |
| **B8** | Recurrent SAC + NinoWorld CVaR | 5 / 4 / 1 (10) | 2.873 | 0.48 | 0.627 | 0.157 | 12.0 | 84.7% | 7.9% | -19.32 |

---

## 4. Kết luận, Giới hạn, Kiểm soát Sổ cái và Phép kiểm Ưu tiên Tiếp theo

### 4.1 Soát lại tổng số lượt theo giao thức (`[tính lại từ artifact]`)

- **Gazebo Policy Đóng băng (`5` suite):** `84` (`fair_v1`) + `84` (`fair_v2`) + `81` (`rand_v2`) + `81` (`rand_v3`) + `81` (`rand_v4`) = **`411` lượt hợp lệ**, **`0` lượt `unknown`**, khớp `411/411` tệp JSON checkpoint.
- **Gazebo Huấn luyện RL (`7` campaign):** `20 + 20 + 20 + 36 + 40 + 40 + 40` = **`216` lượt** (`40` lượt của `ninoai_q1_shot1` đã hoàn tất nhưng campaign đang mở/censored ở bước `calibrate` và `best_step = None`).
- **Gazebo Collect (`4` archive):** `24 + 36 + 36 + 32` = **`128` lượt**.
- **Software Fixture (`1` bộ):** **`50` lượt** (`5` arm × `10` kịch bản unseen).
- **Tổng số lượt đã đối soát:** **`805` lượt** (`0` lượt mất tích trong các bộ đã chốt).

### 4.2 Giới hạn hiện tại và Nguyên nhân giới hạn hiệu năng

1. **Giới hạn điều khiển 1 chiều (scalar `alpha_RL` ở `10 Hz`) + vòng PI vận tốc (`2.0 N·m`):** Không thể bù mô-men vi sai tức thời khi bánh caster bị móc dây cáp (`S3`) hay tải lệch tâm (`S1`, `S4`). Giảm tốc giúp giảm `CT RMSE` trên địa hình vừa (`ID`, `HELD_OUT_RANDOMIZED`) và giảm rung `az_rms` trên `fair_v2` OOD (`p = 0.0122`), nhưng làm mất động năng vượt chướng ngại vật dày (`S3`) hoặc nặng (`S1`).
2. **Governor `B8` hiện can thiệp quá dày (`91.9%–96.8%`):** Ở preset `smooth` (`rand_v4`, `progress_weight = 6.5`) và `conservative` (`fair_v2`), hàm mục tiêu của governor ưu tiên tiến độ hơn bám đề xuất SAC, đẩy `speed_scale` ngược về gần `1.0` và xóa mất lợi thế bám làn của `B4`, đồng thời gánh thêm rủi ro trễ CPU (`safety_hold > 0` trên `12/27` lượt).
3. **Lỗi chưa sửa trong pipeline:** (a) `BestConvergenceTracker` khi resume mất lịch sử cửa sổ trước đó (`ninoai_q1_shot1` có `40/40` đạt nhưng `best_step = None`); (b) `gazebo_env.py` chưa truyền `road_pitch_rad` nên leo dốc vẫn chịu phạt góc pitch; (c) cỡ mẫu `n = 3` seed/layout chưa đủ mạnh để chốt các chênh lệch `< 1.0 cm`.

### 4.3 Ba phép kiểm ưu tiên tiếp theo

1. **Sửa lỗi phục hồi cửa sổ `BestConvergenceTracker` khi resume** (`src/nino_ai/nino_ai/convergence.py`), sau đó hoàn tất `calibrate`, `export` và chạy bộ `q1_benchmark.py` (`n = 10` seed/kịch bản × `6` kịch bản = `60` lượt/arm cho `B0`, `B1`, `B4`, `B8`) ở `1000 Hz` (`min_alpha = 0.82`) để có đủ công suất thống kê (`n = 30` cặp ID, `n = 30` cặp OOD `S1–S3`).
2. **Thử nghiệm lại `B8` với `rl_shield` có ràng buộc `lambda_action` cao hơn và ngân sách độ trễ đo sạch (không tranh CPU):** Mục tiêu kéo tỷ lệ ghi đè governor từ `> 90%` xuống `< 25%` và `safety_hold = 0%` để kiểm chứng liệu `B8` có thực sự giữ được `CT RMSE` của `B4` trong khi tăng tỷ lệ đạt OOD hay không.
3. **Đo độ trễ thực và chạy shadow-mode trên Raspberry Pi 5** trước bất kỳ cân nhắc nào về `hardware_authorized = True`.

### 4.4 Bảng chốt quyết định

| Quyết định | Bằng chứng đủ tới đâu | Điều kiện để xem lại |
| --- | --- | --- |
| **Dùng `B4` (`ninoai_randomized_v4`) làm bản tham chiếu học máy cho ID (`long_hall`) và địa hình ngẫu nhiên chưa thấy** | **Đủ ở mức trung bình có điều kiện** (`rand_v4 B4` đạt `9/9` ID, thắng `B0` `3/3` trên `long_hall` `4.08` vs `5.79 cm`, thắng `6/6` layout ngẫu nhiên chưa thấy `3.71` vs `4.78 cm` `p = 0.0312` với `n=1`/layout, actor thích nghi thực chất `std(α)=0.0634`; nhưng chỉ thắng `5/9` cặp ID `p = 0.2500`, tăng `az_rms` trên `ramp_7cm` và chưa đối đầu `B1` ở `rand_v4`). | Có thêm dữ liệu `n = 10` seed/layout ở 1000 Hz (`q1_benchmark.py`) có đủ cả `B0`, `B1`, `B4`, `B8` xác nhận không tăng `az_rms` quá ngưỡng so với `B0` và `B1`. |
| **Không dùng `B4` để thay `B0` trên tập OOD (`S1–S4`)** | **Đủ rõ** (`B4` thua `B0` ở `fair_v2` `6/12` vs `8/12` và `rand_v4` `5/12` vs `9/12`; cơ chế vật lý rõ: giảm tốc quá sâu dưới `0.85` gây mất đà trên cáp dày và tải lệch). | Bản `min_alpha = 0.82` (`ninoai_q1_shot1` hoặc bản có điều khiển bù lực/lái) đạt `>= B0` trên `S1–S3` với `n >= 10` seed/kịch bản. |
| **Chưa chấp nhận `B8` (SAC + NinoWorld CVaR) để triển khai** | **Đủ rõ để từ chối hiện tại** (`B8` không thắng `B0` ở `4/5` suite OOD, ghi đè SAC `91.9%–96.8%`, dính `safety_hold > 0` trên `12/27` lượt `rand_v4`, và rớt `5/10` trên software fixture do fallback `controlled_crawl`). | Tái thiết kế governor (`gov% < 25%`, `safety_hold = 0%` ở tải thực), sửa fallback tránh kẹt bánh, và chứng minh `B8` thắng ghép cặp cả `B0` lẫn `B4` trên ID và OOD (`n >= 10` seed). |
| **Giữ nguyên `hardware_authorized = False` (chưa đưa lên robot thật)** | **Đủ tuyệt đối** (chưa có đo độ trễ/nhiệt trên Raspberry Pi 5, chưa hiệu chuẩn bán kính bánh `0.0625` vs `0.060 m`, lệch góc gắn IMU `+90°`, chưa chạy shadow-mode). | Hoàn tất toàn bộ 4 cổng phần cứng trong `docs/ninoai/SIM_TO_REAL_AND_SAFETY.md` và xác nhận ổn định trong shadow-mode. |
