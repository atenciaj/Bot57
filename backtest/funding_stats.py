import glob, os
os.chdir(os.path.dirname(os.path.abspath(__file__)))
import numpy as np
vals = []
for f in sorted(glob.glob("data/funding/*.csv")):
    with open(f, encoding="utf-8") as fh:
        next(fh)
        for line in fh:
            p = line.strip().split(",")
            if len(p) >= 3:
                vals.append(float(p[2]) * 100)
a = np.array(vals)
print("n=%d  min=%.4f%%  p10=%.4f  mediana=%.4f  p90=%.4f  max=%.4f" %
      (len(a), a.min(), np.percentile(a, 10), np.median(a), np.percentile(a, 90), a.max()))
for thr in (0.005, 0.01, 0.02, 0.03, 0.05):
    print("|funding|>%.3f%%: %.1f%% de las muestras" % (thr, 100.0 * (np.abs(a) > thr).mean()))
