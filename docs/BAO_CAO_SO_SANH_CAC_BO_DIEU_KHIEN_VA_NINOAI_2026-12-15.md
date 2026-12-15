# Báo cáo So sánh Toàn diện: NinoAI (Gen 1 → Gen 3 v5) và Các Bộ điều khiển Cổ điển & Học tăng cường

**Ngày lập:** 2026-12-15  
**Nhánh / Commit gốc:** `Collecting-datas`  
**Phạm vi dữ liệu:** `runs/ninoai_fair_benchmark_v2/`, `runs/ninoai_ref_targets_v1/` (`s9001..s9006`), `runs/ninoai_gen2_adr_v1/`, `runs/ninoai_gen3_v1..v4/`, `runs/ninoai_gen3_v4/quality_eval_n10/` (`430 eps`, `default URDF`), và `runs/ninoai_gen3_v5/ref_urdf_eval_n10/` (`344 eps`, `ref_urdf`).  
**Mã nguồn & test kiểm chứng:** `src/nino_ai/` (`114 passed, 1 skipped` + `test_dec_ladrc_drive.py: 13 passed`, cờ `-W error`).

---

## 1. Kết luận & Quyết định chính (Executive Verdict)

1. **NinoAI Gen 3 v5 (`ref_urdf`, matched pipeline) đạt trạng thái `Overall Verdict: PASS` toàn diện (`B4` và `B8` đều đạt 8/8 Quality Gates)**:
   - Trên tập `n=10 seeds/cell` (`344` lượt đánh giá trên Gazebo, `86` lượt/nhánh), cả **`NinoAI-B4`** và **`NinoAI-B8`** đều đạt **100.0% khả thi trên 3 map gốc (ID `30/30` lượt đều đạt tốc độ trung bình `≥ 0.55 m/s` và bão hòa mô-men `≤ 30%`)**, vượt qua `B0` (`27/30 = 90.0%`).
   - **`NinoAI-B8` (Recurrent SAC + World Model CVaR Governor)** đứng đầu toàn cục: đạt tỷ lệ hoàn thành chung **`74/86` (`86.0%`, Wilson 95% CI `[77.2%, 91.8%]`)**, **100% (`30/30`) trên cả 3 kịch bản OOD tách lẻ** (`S1` tải nặng lệch tâm `10/10`, `S2` dốc trơn `10/10`, `S3` dây cáp ẩn `10/10`), khoảng an toàn hành lang tối thiểu **`corridor_margin_min = +10.95 cm`** (so với `+0.80 cm` của `B0` và `+0.01 cm` của `B4`), đồng thời **đạt chuẩn Tier 2 + Tier 3** với thể tích Pareto 4 chiều **`HV_4D = 0.176`** (cao nhất trong các nhánh `ref_urdf`).
2. **So với các bộ điều khiển cổ điển và SAC tốc độ đơn (`PID`, `LQR_smooth`, `SMC`, `Pure LADRC`, `DEC_LADRC_soft_lin`, `SAC_SPEED_ONLY_default`, `DEC_LADRC_SAC_responsive`)**:
   - Trên cùng bộ 6 map held-out ngẫu nhiên (`s9001..s9006`, `ref_urdf`, `1000 Hz`, `n=6`), **`NinoAI Gen 3 v5 B4/B8`** đạt **tốc độ cao hơn (`0.607–0.610 m/s` so với `0.577–0.584 m/s` của các bộ SAC ngoài)**, **độ êm dọc trục tương đương hoặc tốt hơn bản North-Star (`VDV_z = 35.20` ở `B4` so với `36.55` ở `DEC_LADRC_SAC_responsive` và tốt hơn hẳn `53.17` của `LQR_smooth`)**, và **điểm tổng hợp `BARN = 0.807–0.812` so với `0.753–0.778`** của các bộ ngoài.
   - Tuy nhiên, khi đọc chỉ số bám đường (`CT_RMSE` và `CT_p95`), **không được cộng gộp trực tiếp** vì 4 bộ ngoài đo sai số ngang dựa trên **AMCL** (mang theo nhiễu định vị `~1–2 cm`), còn NinoAI ghi sai số ngang trên **Truth quỹ đạo Gazebo**.
3. **Vai trò thực sự của `B0_iso` vs `B4` vs `B8` trên `default URDF` và `ref_urdf`**:
   - Trên **`ref_urdf`** (khung xe chuẩn nhẹ đầu): `B0_iso` (`20 Hz` follower + `1000 Hz Dec-LADRC` + lọc thông thấp ISO thuần túy không cần mạng neural) đạt **`74/86` (`86.0%`)**, nhưng **chạy chậm lại đồng loạt**, còn **`B4` & `B8` vượt trội có ý nghĩa thống kê** về giảm xóc đỉnh/năng lượng (`CT_p95` của `B8` giảm còn **`3.24 cm`** vs `4.41 cm` của `B0`, `p_holm = 0.0001`; `CoT` giảm từ `0.254` xuống `0.243–0.247`, `p_holm < 1e-12`).
   - Trên **`default URDF`** (`430 eps`, cảm biến laser mũi nặng `1.3 kg` nhô ra phía trước — môi trường khắc nghiệt hơn): `B0` tụt xuống **`63/86` (`73.3%`, riêng `S3` chỉ `30%`)**, trong khi **`NinoAI-B4` nhảy vọt lên `74/86` (`86.0%`), `S1–S3` đạt `30/30 (100%)`**, chứng minh mạng RL 2-DOF (`alpha` tốc độ + `gamma` điều chỉnh yaw) cứu trực tiếp xe khỏi hiện tượng văng lệch khi khung xe bị mất cân bằng nặng đầu.
4. **Điểm chạm giới hạn vật lý (Physical Limiters)**:
   - Trên cả **mọi bộ điều khiển** (từ cổ điển tới RL v5), 2 bài toán không thể vượt bằng phần mềm thuần là: **(i) `S4_combined_extreme` (`0/10` trên mọi nhánh)** vì tổ hợp tải nặng lệch tâm + dốc trơn + dây cáp đụng trần cứng mô-men bánh **`2.0 N·m`**, và **(ii) map dốc vòng cung `s8002` / `s9010` (`25.74°`)** nơi gầm xe cạ vào đỉnh dốc (`breakover`).

---

## 2. Phân loại Bộ điều khiển & Nguyên tắc So sánh Công bằng

Để đánh giá không thiên lệch theo chuẩn `benchmark-checklist`, các bộ điều khiển được chia thành **3 nhóm giao thức đo thực tế** có ghi rõ khác biệt về **URDF**, **bộ ước lượng (Estimator)** và **tần số vòng lặp**:

| Nhóm / Giao thức | Đại diện được đo | URDF | Vòng trong | Bộ ước lượng đo `CT` | Số lượt (`n`) |
| --- | --- | --- | --- | --- | --- |
| **Track 1: Fair Benchmark v2** (`runs/ninoai_fair_benchmark_v2/`) | `PID`, `LQR`, `SMC`, `Pure LADRC (wc30 / B115)`, `Opt1 LADRC+SAC 100K` vs `NinoAI Gen 1 (B0/B4/B8)` | Ngoài: `ref_urdf`<br>Gen 1: `default` | Ngoài: `500/1000 Hz`<br>Gen 1: `10/500 Hz PI` | Ngoài: **AMCL**<br>Gen 1: **Truth/EKF** | ID: `15` vs `9`<br>OOD: `20` vs `12` |
| **Track 2: North-Star Held-out** (`runs/ninoai_ref_targets_v1/`) | `LQR_smooth`, `DEC_LADRC_soft_lin`, `SAC_SPEED_ONLY_default`, `DEC_LADRC_SAC_responsive` vs `NinoAI Gen 3 v5` | **Đồng nhất `ref_urdf`** | **Đồng nhất `1000 Hz Dec-LADRC`** | Ngoài: **AMCL**<br>NinoAI: **Truth** | **`n = 6`** (`s9001..s9006`) |
| **Track 3: Đánh giá thống kê quy mô lớn** (`gen3_v4` & `gen3_v5`) | `B0` (1000 Hz base), `B0_iso` (ISO speed filter), `B1` (reactive gov), `B4` (2-DOF RL Actor), `B8` (RL + World Model CVaR Governor) | v4 default: `default` (`430 eps`)<br>v5 ref: `ref_urdf` (`344 eps`) | **`20 Hz` High-level + `1000 Hz` Dec-LADRC** | **Truth** (`truth_ct_rmse_cm`) & **Est** (`est_ct_rmse_cm`) | **`n = 10 seeds/cell`** (`86` lượt/nhánh) |

> **Giải thích nhanh 5 nhánh nội bộ của NinoAI Gen 3:**
> - **`B0` (`NinoAI-B0`)**: Bộ bám đường thuần túy chạy `100%` tốc độ mục tiêu (`alpha = 1.0`) trên nền vòng trong `1000 Hz Dec-LADRC`.
> - **`B0_iso` (`NinoAI-B0-iso`)**: Giống `B0` nhưng gắn thêm bộ lọc giảm tốc phản ứng dựa trên chỉ số rung ISO (`ISO 2631`) — dùng làm đối chứng "không học máy".
> - **`B1` (`NinoAI-B1`)**: Bộ bám đường + Governor phản ứng cắt tốc độ khi phát hiện sai số hoặc gia tốc tức thời tăng vọt.
> - **`B4` (`NinoAI-B4`)**: **Recurrent SAC (GRU + Asymmetric Critic)** xuất 2 bậc tự do: `alpha ∈ [0.78, 1.0]` (giảm tốc chủ động trước chướng ngại) và `gamma` (bù/cắt góc lái `yaw`).
> - **`B8` (`NinoAI-B8`)**: **`B4` + NinoWorld (ensemble 5 mạng world model dự báo đa bước)** + **CVaR Safety Governor & Supervisor** sàng lọc lệnh theo rủi ro đuôi 5% tệ nhất trước khi đẩy xuống `1000 Hz Dec-LADRC`.

---

## 3. Lộ trình Tiến hóa NinoAI & Cơ cấu Kết quả (`Gen 2 → Gen 3 v5`)

Biểu đồ đường dưới đây cho thấy quá trình khắc phục từng nút thắt qua 8 mốc nâng cấp (từ `Gen 2 Rand v4` đến `Gen 3 v5`) và diễn biến hội tụ của 120 episode huấn luyện `Gen 3 v5`:

![Hình 1: Lộ trình tiến hóa NinoAI và quá trình học RL 120 episodes](assets/ninoai_comparison_20261215/fig1_evolution_line_and_learning.png)

Các bước nhảy chính nhìn thấy trực tiếp trên **Hình 1**:
- **Từ `Gen 3 v1` (`CT = 6.24–6.49 cm`) sang `Gen 3 v2` (`CT = 1.60–1.61 cm`)**: Việc chuyển sang **không gian hành động 2 bậc tự do (`alpha` + `yaw gamma`)** và kích thích trực giao góc lái khi huấn luyện giúp sai số bám đường giảm hơn **3.8 lần** ngay lập tức.
- **Từ `Gen 3 v3` sang `Gen 3 v4 → v5` (`CT = 1.08–1.32 cm` trên ID, `best_step = 1825` ở ep 74)**: Thêm **PID-Lagrangian giữ sàn tốc độ `≥ 0.55 m/s`**, nâng `min_alpha = 0.78`, thu thập dữ liệu world model khớp đúng `ref_urdf` (`CF_MC = 72.92% ≥ 70%`), và dùng tỷ lệ bão hòa mô-men cửa sổ chuẩn xác (`window_torque_sat_frac`) giúp đường **Khả thi Tier 1 trượt 20-ep** duy trì ổn định quanh **`85–95%`** ở nửa sau quá trình học.

Để hiểu rõ **vì sao tỷ lệ "Khả thi toàn cục" (`Feasible Pass%`) chỉ dừng ở `58.1%` (`50/86`) dù "Hoàn thành nhiệm vụ" (`Mission Pass%`) lên tới `86.0%` (`74/86`)**, **Hình 2** bóc tách toàn bộ 86 lượt thử của `NinoAI-B8` và so sánh với hiệu ứng trên `default URDF`:

![Hình 2: Cơ cấu kết quả và phân rã không khả thi bằng biểu đồ Pie & Donut](assets/ninoai_comparison_20261215/fig2_outcomes_pie_donut.png)

Nhìn vào biểu đồ Donut (**Hình 2A–B**):
- Toàn bộ **`100%` (`30/30`) lượt ID trên 3 map chuẩn của `B8` đều vừa Pass vừa Khả thi (`100%`)**.
- `24/86` lượt (`27.9%`) Pass nhiệm vụ nhưng bị gắn nhãn "không khả thi" đều rơi vào các kịch bản OOD ép tải nặng/ma sát thấp/cáp cao (`S1`, `S2`, `S3`), nơi mô-men bám vượt trần `30% sat` hoặc tốc độ trung bình tụt nhẹ dưới `0.55 m/s` để giữ xe không lật/văng.
- Toàn bộ `12/86` lượt không Pass của `B8` gồm đúng **`10/10` lượt `S4_combined_extreme`** và **`2/86` dốc vòm `s8002` + `s9010`** — tức là trên toàn bộ **`30/30` lượt OOD đơn lẻ (`S1+S2+S3`)**, **`NinoAI-B8` đạt `100%` không trượt một lượt nào**.

---

## 4. Đối chiếu trực diện trên `s9001..s9006` (`ref_urdf`, `1000 Hz`, `n = 6`)

Đây là tập kiểm thử công bằng nhất giữa **4 bộ điều khiển mạnh nhất chọn lọc từ nhánh điều khiển mô-men (`LQR_smooth`, `DEC_LADRC_soft_lin`, `SAC_SPEED_ONLY_default`, `DEC_LADRC_SAC_responsive`)** và **`NinoAI Gen 3 v5 (B0, B4, B8)`** trên cùng khung xe `ref_urdf` và vòng trong `1000 Hz`.

| Bộ điều khiển | Pass (`n=6`) | Feas (`n=6`) | Nguồn `CT` | `CT_RMSE` (cm) | `CT_p95` (cm) | Tốc độ TB (m/s) | `az_rms` (m/s²) | `VDV_z` (m/s^1.75) | `T_rec` (s) | `CoT` | `Sat` (%) | `BARN` |
| --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `LQR_smooth` | `6/6` | `5/6` | `AMCL` | `3.89` | `8.00` | `0.603` | `5.708` | `53.17` | `0.451` | `0.242` | `14.8` | `0.778` |
| `DEC_LADRC_soft_lin` | `6/6` | **`6/6`** | `AMCL` | `4.56` | `9.23` | `0.601` | `5.066` | `48.16` | `0.379` | `0.242` | **`14.2`** | `0.776` |
| `SAC_SPEED_ONLY_default` | `5/6` | `4/6` | `AMCL` | `4.23` | `8.71` | `0.577` | `4.569` | `44.49` | **`0.253`** | **`0.236`** | `14.9` | `0.620` |
| `DEC_LADRC_SAC_responsive` *(North-Star)* | `6/6` | `5/6` | `AMCL` | `3.86` | `8.08` | `0.584` | **`4.048`** | `36.55` | `0.337` | `0.239` | `15.7` | `0.753` |
| **`NinoAI Gen 3 v5 B0`** *(slice 6 ep)* | `6/6` | — | `Truth` | `2.51` | — | **`0.633`** | `4.835` | — | — | — | — | — |
| **`NinoAI Gen 3 v5 B4`** | `6/6` | `5/6` | `Truth` | `2.42` | `5.39` | `0.610` | `4.100` | **`35.20`** | `0.330` | `0.240` | `18.0` | **`0.812`** |
| **`NinoAI Gen 3 v5 B8`** | `6/6` | `5/6` | `Truth` | **`2.07`** | **`4.52`** | `0.607` | `4.370` | `39.90` | `0.310` | `0.241` | `17.0` | `0.807` |

![Hình 3: Đối chiếu trực tiếp trên s9001..s9006 bằng biểu đồ cột nhóm](assets/ninoai_comparison_20261215/fig3_heldout_s9001_s9006_bars.png)

![Hình 4: Hồ sơ đa chiều Radar và Biên Pareto VDV_z vs CT_p95](assets/ninoai_comparison_20261215/fig4_radar_and_pareto_hv.png)

**Nhận xét kỹ thuật từ Hình 3 & Hình 4:**
1. **Về khả năng giảm xóc mà không đánh đổi tốc độ**: `LQR_smooth` và `DEC_LADRC_soft_lin` đạt tốc độ tốt (`0.601–0.603 m/s`) nhưng liều rung tích lũy **`VDV_z` cao tới `48.16–53.17`**. Trong khi đó `DEC_LADRC_SAC_responsive` kéo được `VDV_z` xuống `36.55` nhưng phải hy sinh tốc độ xuống `0.584 m/s`. **`NinoAI Gen 3 v5 B4` đạt `VDV_z = 35.20` (thấp nhất toàn bảng `s9001..s9006`) đồng thời giữ tốc độ `0.610 m/s` (nhanh hơn North-Star `+4.5%`)**.
2. **Về tính ổn định thực thi**: `SAC_SPEED_ONLY_default` chỉ dùng RL chỉnh tốc độ bị hỏng 1/6 lượt (`s9004`, đạt đích nhưng trượt mission pass, `BARN = 0.620`), trong khi kiến trúc 2-DOF (`alpha` + `gamma`) + World Model CVaR của NinoAI đạt `6/6` (`BARN = 0.807–0.812`).
3. **Biên Pareto (`Hình 4B`)**: Tập điểm `NinoAI v5 (n=86)` nằm sát góc tối ưu phía dưới bên trái (trên `s9001..s9006` lẫn toàn cục `n=86`), tạo thành một cặp cân bằng giữa **`B8`** (ưu tiên cực tiểu hóa độ lệch biên `CT_p95 = 3.24 cm` và giữ lề hành lang `+10.95 cm`) và **`B4`** (ưu tiên cực tiểu hóa liều rung `VDV_z = 34.48`).

---

## 5. Bản đồ nhiệt tổng hợp xuyên suốt mọi Bộ điều khiển (`Fair v2 → Gen 3 v5`)

**Hình 5** tổng hợp toàn bộ bức tranh tỷ lệ Pass qua 6 nhóm bài kiểm thử (`ID 3-Map`, `Held-out`, `OOD S1`, `OOD S2`, `OOD S3`, `OOD S4`) từ chiến dịch đầu tiên (`Fair Benchmark v2`) tới bộ dữ liệu `n=10 seeds/cell` mới nhất:

![Hình 5: Bản đồ nhiệt so sánh xuyên suốt mọi bộ điều khiển và kịch bản](assets/ninoai_comparison_20261215/fig5_heatmap_cross_controllers.png)

Điểm nổi bật trên **Hình 5**:
- **Các bộ cổ điển (`PID`, `LQR`, `SMC`, `Pure LADRC`) gãy nặng ở `S1` (tải trọng nặng bất đối xứng)**: `LQR` và `SMC` đều **`0.0%` trên `S1`**, `PID` và `Pure LADRC B115` chỉ **`20.0%`**. Bộ lai `Opt1 LADRC+SAC 100K` nâng `S1` lên **`60.0%`**.
- **NinoAI Gen 3 khắc phục triệt để điểm yếu này**: Trên `ref_urdf (n=10)`, **`NinoAI-B8` đạt `100.0%` trên cả `S1`, `S2`, `S3`** và **`91.7%` (`11/12`) trên `Held-out 12 maps`** (duy nhất `s9010` trượt do đỉnh dốc vòm `25.74°`).
- **Tác dụng thực của RL khi gặp phần cứng lệch trọng tâm (`default URDF`)**: Khi dùng `default URDF`, `B0` chỉ đạt `30.0%` trên `S3` và `70.0%` trên `S1`, nhưng `NinoAI-B4` vẫn đạt **`100.0%` trên toàn bộ `S1`, `S2`, `S3`**.

---

## 6. Kiểm định thống kê quy mô lớn (`n = 10 seeds/cell`: `344 eps` `ref_urdf` & `430 eps` `default URDF`)

| Chiến dịch / Nhánh | Pass (`n=86`) [Wilson 95% CI] | Feas (`n=86`) | ID Feas (`n=30`) | `BARN IQM` [95% Boot CI] | `CT_RMSE` / `CT_p95` (cm) | `az_rms` / `VDV_z` | `CoT` | `HV_4D` | Gates & Tiers |
| --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | --- |
| **v5 `ref_urdf`: `B0`** | `73/86` (`84.9%`) `[75.8, 90.9]` | `49/86` (`57.0%`) | `90.0%` | `0.824` `[0.790, 0.856]` | `2.04` / `4.41` | `4.57` / `39.68` | `0.254` | `0.160` | Baseline |
| **v5 `ref_urdf`: `B0_iso`** | `74/86` (`86.0%`) `[77.2, 91.8]` | **`52/86` (`60.5%`)** | **`100.0%`** | `0.792` `[0.764, 0.820]` | `1.64` / `3.48` | `4.38` / `38.93` | `0.246` | `0.168` | Non-ML ref |
| **v5 `ref_urdf`: `B4`** | `72/86` (`83.7%`) `[74.5, 90.0]` | `51/86` (`59.3%`) | **`100.0%`** | `0.785` `[0.763, 0.804]` | `1.88` / `4.13` | **`3.90`** / **`34.48`** | **`0.243`** | `0.172` | **8/8 PASS**, Tier 2 |
| **v5 `ref_urdf`: `B8`** | **`74/86` (`86.0%`) `[77.2, 91.8]`** | `50/86` (`58.1%`) | **`100.0%`** | `0.786` `[0.755, 0.816]` | **`1.54`** / **`3.24`** | `4.09` / `37.04` | `0.247` | **`0.176`** | **8/8 PASS**, **Tier 2+3** |
| **v4 `default`: `B0`** | `63/86` (`73.3%`) `[63.1, 81.5]` | `41/86` (`47.7%`) | `66.7%` | `0.750` `[0.614, 0.821]` | `2.01` / `4.18` | `3.69` / `32.93` | — | `0.155` | Baseline |
| **v4 `default`: `B1`** | `71/86` (`82.6%`) `[73.2, 89.1]` | `34/86` (`39.5%`) | — | `0.686` `[0.648, 0.719]` | **`1.72`** / `3.88` | **`3.12`** / **`29.99`** | — | `0.173` | **8/8 PASS**, Tier 3 |
| **v4 `default`: `B4`** | **`74/86` (`86.0%`) `[77.2, 91.8]`** | `39/86` (`45.3%`) | — | `0.733` `[0.701, 0.764]` | `1.85` / `3.94` | `3.89` / `35.57` | — | **`0.178`** | **Tier 3 (`p=0.0019`)** |
| **v4 `default`: `B8`** | `67/86` (`77.9%`) `[68.1, 85.4]` | `37/86` (`43.0%`) | — | `0.727` `[0.640, 0.767]` | `1.75` / **`3.80`** | `3.67` / `33.81` | — | `0.164` | WM on `v4` mismatch |

![Hình 6: Khoảng tin cậy 95% BARN IQM và Kiểm định cặp Wilcoxon-Holm](assets/ninoai_comparison_20261215/fig6_n10_ci_forest_and_wilcoxon.png)

**Giải thích hiện tượng trên Hình 6:**
- **Vì sao `BARN IQM` của `B0` (`0.824`) lại cao hơn `B4/B8` (`0.785–0.786`) trong khi `HV_4D` và mọi gate an toàn đều nghiêng về `B8` (`0.176`)?**  
  Công thức điểm BARN thưởng rất mạnh cho tốc độ thuần (`B0` chạy hết ga `alpha = 1.0`, trung bình `0.635 m/s`), và `IQM` cắt bỏ 25% tệ nhất (nơi `B0` hay trượt ở `S1`/`S4` hoặc sát lề `+0.80 cm`), nên `BARN IQM` ưu ái `B0`. Ngược lại, **`HV_4D` (4D Hypervolume)** và kiểm định cặp **Wilcoxon-Holm (`n = 73` cặp cùng đạt)** chứng minh **`B8` giảm sai số đỉnh `CT_p95` tới `26.5%` (`p_holm = 0.0001`) và giảm tiêu hao năng lượng vận chuyển `CoT` (`p_holm = 8.7e-13`)**, còn **`B4` giảm liều rung tích lũy `VDV_z` `13.1%` và xóc đứng `az_rms` `14.7%`**.
- **Vì sao `B8` trên `v4 default` (`77.9%`) kém hơn `v5 ref_urdf` (`86.0%`)?**  
  Ở `v4`, World Model học trên tập trộn/chưa đồng nhất hoàn toàn với `ref_urdf` vs `default`. Khi `v5` thu thập `48` episode chuẩn khớp chính xác hình học & động lực học (`CF_MC = 72.92%`, sai số dự báo 1 bước `val_1step_rmse = 0.6345`), **`B8` bứt phá thành nhánh mạnh nhất và giữ lề hành lang lớn nhất (`+10.95 cm`)**.

---

## 7. Hạn chế còn lại & Khuyến nghị tiếp theo

1. **Giới hạn phần cứng trong mô phỏng**: `S4_combined_extreme` (`0/10`) và các đỉnh dốc quá gắt (`s8002`, `s9010` `25.74°`) là giới hạn vật lý của mô-men đỉnh `2.0 N·m` và khoảng sáng gầm. Không nên cố điều chỉnh hàm thưởng RL để ép xe leo vượt ngưỡng vật lý này vì sẽ gây bão hòa mô-men nghiêm trọng trên đường bình thường.
2. **Khoảng trống OOD Feasibility (`25.0%` trên OOD)**: Trên địa hình tải trọng quá nặng hoặc ma sát trơn (`S1–S3`), `B4/B8` ưu tiên giữ an toàn (đạt `100%` hoàn thành nhiệm vụ ở `B8`) bằng cách chạy chậm dưới `0.55 m/s` hoặc dùng trên `30%` mô-men bão hòa. Đây là đánh đổi hợp lý cho an toàn thực tế.
3. **Bước kế tiếp (Tier 5 — Đưa ra xe thật / STM32H7)**:
   - Đóng gói trọng số `.npz` đã xuất ở `runs/ninoai_gen3_v5/export/` (sai số parity numpy vs PyTorch `5.96e-7`, độ trễ suy luận actor `0.904 ms`, toàn ống `B8` `p99 = 24.87 ms < 50 ms` của chu kỳ `20 Hz`).
   - Chạy **Shadow Mode** trên robot thật kết nối `Dec-LADRC 1000 Hz` dưới STM32H7: ghi `alpha`, `gamma` do NinoAI đề xuất song song với bộ bám đường cổ điển trước khi mở quyền điều khiển chủ động ngoài thực tế.
