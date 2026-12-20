# NinoBot — Branch `stage-5`: Triển khai Robot thật (Pi 5 + STM32H7 + NinoAI Shadow Mode)

> **Phạm vi nhánh `stage-5`:** Nhánh chuyên biệt cho **Giai đoạn 5 — Chuyển giao Sim-to-Real lên phần cứng thật** (`Raspberry Pi 5` + `STM32H7` + `CyberGear CAN` + `1000 Hz Dec-LADRC` + `NinoAI Gen 3 v5`).  
> Kết quả Giai đoạn 1–4 trong mô phỏng (`Overall Verdict: PASS`, `344 eps ref_urdf`) và báo cáo đối chiếu chi tiết xem tại [docs/BAO_CAO_SO_SANH_CAC_BO_DIEU_KHIEN_VA_NINOAI_2026-12-15.md](docs/BAO_CAO_SO_SANH_CAC_BO_DIEU_KHIEN_VA_NINOAI_2026-12-15.md).

---

## 1. Kiến trúc & Hiện trạng Đầu vào của Giai đoạn 5

| Thành phần | Đường dẫn trong branch `stage-5` | Trạng thái / Thông số đã kiểm chứng |
| --- | --- | --- |
| **Trọng số AI đã xuất (thuần NumPy)** | `runs/ninoai_gen3_v5/export/ninoai_actor.npz` | `290,116 B` (`feature_dim=18`, `latent_dim=32`, `obs_dim=62`, `action_dim=1`, `alpha ∈ [0.78, 1.00]`, sai số parity vs PyTorch `5.96e-7`) |
| **Độ trễ suy luận đã kiểm** | `runs/ninoai_gen3_v5/export/export_report.json` | Actor NumPy: `0.904 ms` TB / `1.458 ms` max; Toàn ống `B8` (`p99 = 24.87 ms < 50 ms`) |
| **Mã nguồn suy luận không cần PyTorch** | `src/nino_ai/nino_ai/export_npz.py` (`NumpyNinoAIActor`) | Chỉ cần `numpy`, kiểm SHA-256 contract (`3f6d52bb4735...`) khi nạp |
| **Cầu nối & Khóa an toàn phần cứng** | `src/nino_ai/nino_ai/runtime.py` (`V4V5SnapshotBridge`), `safety.py` (`SafetySupervisor`) | Mặc định **`hardware_authorized: false`** (cấm gửi lệnh thẳng ra xe thật nếu chưa qua Shadow Gate) |
| **Điều khiển vòng trong 1000 Hz** | `src/nino_ai/config/dec_ladrc_gen3_1000hz.yaml`, `dec_ladrc_drive.py` | Chốt trần `max_velocity_control_torque = 2.0 N·m`, slew `10.0 N·m/s`, vệt bánh `0.3427 m`, bán kính `0.0625 m` |
| **Bộ thu & kiểm kê Raspberry Pi 5 + STM32** | `src/nino_pi/` (`hardware_audit.py`, `collect_real_data.py`, `causal_alignment.py`, `mode_protocol.py`) | Sẵn sàng kiểm kê chỉ đọc, thu rosbag giới hạn, căn chỉnh nhân quả và bắt tay quyền STM32 (`/nino/control_request`) |

---

## 2. Quy tắc An toàn Bắt buộc

1. **Không mở quyền bánh ngay từ đầu:** Giữ `hardware_authorized: false` trong suốt **Bước 5.1 → 5.3**. Robot thật phải chạy 100% bằng vòng điều khiển cổ điển và tay điều khiển RC có **nút dừng khẩn cấp cứng (`RC_STOP`)**.
2. **Không copy build x86 lên Raspberry Pi 5 (`aarch64`):** Chỉ đồng bộ source code (`src/nino_pi`, `src/nino_ai`, file `.npz`) và build trực tiếp trên Pi 5 (Ubuntu 24.04 arm64 + ROS 2 Jazzy).
3. **Không suy đoán tham số phần cứng:** Mọi thông số IMU, encoder, khối lượng, vệt bánh, độ trễ USB-CAN phải điền bằng kết quả đo thực tế vào bản sao của [src/nino_pi/config/real_session.template.json](src/nino_pi/config/real_session.template.json) (giữ `null` nếu chưa đo).

---

## 3. Lộ trình Thực thi Giai đoạn 5 (Theo Đúng Thứ tự)

### Bước 5.1 — Kiểm kê Phần cứng Đứng yên & Xác minh Luồng Quyền (`Pi 5 ↔ STM32H7`)

*Mục tiêu: chốt đúng tên topic, tần số thật, chiều IMU/encoder và luồng `RC_STOP` trước khi chạy thử.*

1. **Kiểm tra nhanh trên Raspberry Pi 5 (chỉ đọc, không phát lệnh motor):**

```bash
source /opt/ros/jazzy/setup.bash
# Source thêm workspace driver phần cứng nếu có, sau đó chạy:
bash src/nino_pi/scripts/check_pi.sh | tee ~/nino_pi_check.txt
```

2. **Chạy kiểm kê chỉ đọc 60 giây khi robot đứng yên (khởi động IMU & STM32 micro-ROS agent ở cửa sổ riêng):**

```bash
# Ví dụ mở micro-ROS agent qua USB CDC (kiểm lại đúng /dev/ttyACM* thực tế)
ros2 run micro_ros_agent micro_ros_agent serial --dev /dev/ttyACM0 --baudrate 921600 -v 3

# Kiểm kê cấu trúc sensor (chỉ đọc, không phát /cmd_vel hay /motor_enable)
/usr/bin/python3 src/nino_pi/nino_pi/hardware_audit.py \
  --duration 60 \
  --output "$HOME/nino_audits/$(date +%Y%m%d_%H%M%S)"
```

3. **Kiểm offline bộ thu dữ liệu STM32 + IMU (`--check`, chưa ghi đĩa thật):**

```bash
nino_cfg="$HOME/nino_collection_config/stm32_usb"
mkdir -p "$nino_cfg"
cp --update=none src/nino_pi/config/stm32_usb_imu_collection.json "$nino_cfg/imu_topics.json"
cp --update=none src/nino_pi/config/stm32_usb_collection.json     "$nino_cfg/full_topics.json"
cp --update=none src/nino_pi/config/stm32_usb_collection_qos.yaml "$nino_cfg/qos.yaml"
cp --update=none src/nino_pi/config/stm32_usb_session.template.json "$nino_cfg/session.json"
# Chỉnh session.json: thay session_id khỏi tiền tố EDIT_ trước khi thu thật

PYTHONPATH=src/nino_pi /usr/bin/python3 -m nino_pi.collect_real_data \
  --config "$nino_cfg/imu_topics.json" \
  --session "$nino_cfg/session.json" \
  --qos "$nino_cfg/qos.yaml" \
  --output "$HOME/nino_real_data/stage5_check" \
  --check
```

4. **Điền hồ sơ phần cứng thực & đo đáp ứng bánh tốc độ thấp:**
   - Tham khảo chi tiết tại [src/nino_pi/STM32_USB_INTEGRATION.md](src/nino_pi/STM32_USB_INTEGRATION.md), [src/nino_pi/REAL_DATA_COLLECTION.md](src/nino_pi/REAL_DATA_COLLECTION.md), và [src/nino_pi/WHEEL_RESPONSE_PROTOCOL.md](src/nino_pi/WHEEL_RESPONSE_PROTOCOL.md).
   - Xác minh chuỗi authority STM32 qua `src/nino_pi/nino_pi/mode_protocol.py` (`/nino/control_request`, `/nino/control_state`).

- **Cổng Đạt Bước 5.1:** Có `hardware_audit` đạt chuẩn, xác nhận đủ dấu IMU + chiều thuận/nghịch 2 encoder + `RC_STOP` cắt ngay lập tức + đo được độ trễ vòng kín thực tế `Pi 5 ↔ STM32H7`.

---

### Bước 5.2 — Kiểm chứng Runtime Thuần NumPy trên Pi 5 (`ninoai_actor.npz`) & Shadow Node

*Mục tiêu: chạy kiểm thử gói `ninoai_actor.npz` chỉ bằng NumPy trên Pi 5, nối với `V4V5SnapshotBridge` và xuất đề xuất lên `/nino/residual/shadow_trace` ở `20 Hz` (không điều khiển bánh).*

1. **Kiểm tra nạp trọng số `Gen 3 v5` thuần NumPy (trên máy phát triển hoặc Pi 5 chỉ cần `numpy`):**

```bash
PYTHONPATH=src/nino_ai:src/nino_rl:src/nino_control python3 - <<'EOF'
import time, numpy as np
from nino_ai.export_npz import NumpyNinoAIActor

actor = NumpyNinoAIActor.from_npz("runs/ninoai_gen3_v5/export/ninoai_actor.npz")
print(f"Loaded OK | feat={actor.feature_dim} latent={actor.latent_dim} obs={actor.obs_dim} act={actor.action_dim} alpha=[{actor.envelope.min_alpha}, {actor.envelope.max_alpha}]")
t0 = time.perf_counter()
for _ in range(100):
    actor.encode_features(np.zeros(actor.feature_dim, dtype=np.float32))
    act, (alpha, yaw_res), _ = actor.select_controls(np.zeros(actor.obs_dim, dtype=np.float32), np.zeros(actor.action_dim, dtype=np.float32))
dt_ms = (time.perf_counter() - t0) * 1000.0 / 100.0
print(f"Avg step latency: {dt_ms:.3f} ms | sample alpha={alpha:.4f}, yaw_res={yaw_res:.4f}")
EOF
```

2. **Chạy unit test cốt lõi của `nino_ai` & `nino_pi` trước khi lên xe:**

```bash
source /opt/ros/jazzy/setup.bash
export CUDA_VISIBLE_DEVICES=""
export PYTHONPATH="$PWD/src/nino_ai:$PWD/src/nino_rl:$PWD/src/nino_control${PYTHONPATH:+:$PYTHONPATH}"

.venv/bin/python -m pytest -W error src/nino_ai/test/test_dec_ladrc_drive.py
.venv/bin/python -m pytest -W error src/nino_ai/test/ --ignore=src/nino_ai/test/test_dec_ladrc_drive.py

# Kiểm thử phần cứng, thu dữ liệu thật, căn chỉnh nhân quả và protocol quyền STM32 (nino_pi)
(cd src/nino_pi && /usr/bin/python3 -m pytest \
  test/test_hardware_audit.py \
  test/test_causal_alignment_and_qc.py \
  test/test_collect_real_data.py \
  test/test_mode_protocol.py \
  test/test_state_monitor.py -q)
```

3. **Tích hợp ROS 2 Shadow Node trên Pi 5 (công việc code của nhánh `stage-5`):**
   - Đọc `/imu/data`, `/motor_fb` (hoặc `/joint_states`), `/odom`, `/cmd_vel` qua `V4V5SnapshotBridge`.
   - Suy luận `NumpyNinoAIActor` + `SafetySupervisor` ở `20 Hz` (`control_dt_s = 0.05 s`).
   - Ghi nhận và xuất JSON lên `/nino/residual/shadow_trace` (đúng schema của [src/nino_pi/nino_pi/causal_alignment.py](src/nino_pi/nino_pi/causal_alignment.py)) mà **tuyệt đối không publish đè `/cmd_vel`**.

- **Cổng Đạt Bước 5.2:** Độ trễ `NumpyNinoAIActor` trên CPU ARM của Pi 5 có `p99 < 15 ms` khi Nav2/SLAM đang chạy song song; `0%` quá hạn `50 ms`.

---

### Bước 5.3 — Chạy Shadow Mode Ngoài Thực Địa (`>= 20` Lượt)

*Mục tiêu: kiểm tra mức độ khớp phân phối Sim-to-Real khi xe chạy nền cổ điển qua sàn phẳng, dây cáp thật và gờ/dốc.*

1. **Thu `>= 20` phiên thật** (sàn sạch, 1–5 sợi cáp thực tế, gờ nối sàn/dốc thấp, có thay tải nhẹ) cùng topic `/nino/residual/shadow_trace` bằng `nino_pi.collect_real_data`.
2. **Đánh giá offline Sim-to-Real Gap:**
   - **Phân phối 18 feature chuẩn hóa:** `p95` mọi feature nằm trong `[-4.0, +4.0]` (không vọt biên do sai trục IMU hoặc sai `motor_load_proxy`).
   - **Độ mượt lệnh đề xuất:** `|Delta alpha| p95 <= 0.15 / tick` (AI không bị rung nhiễu theo xung IMU thật).
   - **Phản ứng đúng ngữ cảnh:** `alpha_rl` hạ tốc tại đúng cửa sổ bánh chạm dây cáp / gờ sàn, giữ gần `1.0` trên sàn phẳng.
   - **Kiểm tra mở rộng `B8` offline:** Đo tốc độ chạy đủ 5-model `NinoWorldEnsemble` + `CVaRGovernor` trên log thật ở Pi 5 (`p99 < 35 ms`) và mức độ bất định (`epistemic_uncertainty`).

---

### Bước 5.4 — Mở Quyền Điều khiển Chủ động Theo 3 Nấc & Đối chứng A/B

Chỉ bật `hardware_authorized: true` sau khi **toàn bộ cổng Bước 5.1 → 5.3 đều PASS**:

1. **Nấc A (Alpha bảo thủ):** Khóa dải `alpha ∈ [0.85, 1.00]`, `max_yaw_residual_rad_s = 0.0`, có `SafetySupervisor` + `RC_STOP` trực chiến → chạy kiểm tra `5–10` lượt.
2. **Nấc B (Dải `Gen 3 v5` chuẩn):** Mở `alpha ∈ [0.78, 1.00]`, bật thêm `B8` CVaR Governor nếu `p99 < 35 ms` và bất định World Model ổn định trên log thật.
3. **Nấc C (Thử nghiệm A/B đối chứng trên sân thật, `n >= 10` lượt/nhánh):** Đọ luân phiên **`B0` (cổ điển thuần) vs `NinoAI-B4` vs `NinoAI-B8`** trên cùng tuyến & chướng ngại vật (đo bằng IMU + encoder + mốc đối chứng độc lập) về `VDV_z` / `az_peak`, độ lệch ngang, thời gian phục hồi `T_rec` và thời gian hoàn thành.

---

### Bước 5.5 — Fine-tune Bằng Dữ liệu Thật & Mở rộng Cảm biến (Tùy chọn)

- **Nếu phát hiện sai lệch tiếp xúc giữa Gazebo và nền/dây thật:** Dùng chính các rosbag đã căn nhân quả từ Bước 5.3–5.4 để fine-tune lại `NinoWorldEnsemble`.
- **Nếu cần giảm tốc *trước* khi bánh chạm dây cao / ổ gà:** Bổ sung cảm biến nhìn sàn phía trước (ToF array / Depth / LiDAR chúc) thỏa điều kiện quãng dừng $d_{\text{thấy}} \ge v t_{\text{trễ}} + \frac{v^2}{2 a_{\text{hãm,min}}} + d_{\text{biên}}$.

---

## Tài liệu Liên quan trong Nhánh

- Tổng hợp & biểu đồ benchmark Sim: [docs/BAO_CAO_SO_SANH_CAC_BO_DIEU_KHIEN_VA_NINOAI_2026-12-15.md](docs/BAO_CAO_SO_SANH_CAC_BO_DIEU_KHIEN_VA_NINOAI_2026-12-15.md)
- Thu thập dữ liệu trên Pi 5: [src/nino_pi/REAL_DATA_COLLECTION.md](src/nino_pi/REAL_DATA_COLLECTION.md)
- Tích hợp STM32H7 qua USB: [src/nino_pi/STM32_USB_INTEGRATION.md](src/nino_pi/STM32_USB_INTEGRATION.md)
- Giao thức thử đáp ứng bánh: [src/nino_pi/WHEEL_RESPONSE_PROTOCOL.md](src/nino_pi/WHEEL_RESPONSE_PROTOCOL.md)
- Hướng dẫn tổng quan `nino_pi`: [src/nino_pi/README.md](src/nino_pi/README.md)
