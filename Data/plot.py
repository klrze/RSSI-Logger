import pandas as pd
import matplotlib.pyplot as plt

df = pd.read_csv(r"C:\Users\klari\Desktop\RF_Project\data_none_and_flat.csv")

configs = [
    ("none", "No Reflector (Baseline)", "#1f77b4"),
    ("flat_15x15", "Flat 15×15 cm Foil", "#d62728"),
]

fig, ax = plt.subplots(figsize=(8, 5))

for cfg, label, color in configs:
    sub = df[df["reflector_cfg"] == cfg]
    avg = sub.groupby("angle_deg")["rssi_dbm"].mean().sort_index()

    ax.plot(
        avg.index, avg.values,
        marker="o", linewidth=2.5, color=color, label=label
    )

ax.set_title("2.4 GHz RSSI vs. Angle: Baseline vs. Flat 15×15 cm Foil", fontsize=13)
ax.set_xlabel("Station A Rotation Angle (degrees)")
ax.set_ylabel("RSSI (dBm) — Higher (closer to 0) is stronger")
ax.set_xticks([0, 25, 45, 90])
ax.set_ylim(-85, -55)
ax.grid(True, linestyle="--", alpha=0.4)
ax.legend()

plt.tight_layout()
plt.savefig("rssi_vs_angle_simple.png", dpi=200)
plt.show()