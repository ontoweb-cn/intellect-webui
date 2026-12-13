#!/bin/bash
# webui v0.8.18 release 监视:终态 → harbor 镜像验证 → 清锁
source ~/.config/intellect/jenkins.env
OUT="$(cd "$(dirname "$0")/.." && pwd)/watch-webui-release.txt"
: > "$OUT"
for i in $(seq 1 60); do
  R=$(curl -sg --max-time 20 -u "$JENKINS_USER:$JENKINS_TOKEN" \
    "$JENKINS_URL/job/$JENKINS_FOLDER/job/intellect-webui-release/lastBuild/api/json?tree=number,building,result" 2>/dev/null)
  BUILDING=$(echo "$R" | python3 -c "import json,sys;print(json.load(sys.stdin).get('building'))" 2>/dev/null)
  echo "$(date '+%H:%M:%S') $R" >> "$OUT"
  if [ "$BUILDING" = "False" ]; then
    echo "FINAL $R" >> "$OUT"
    sleep 30
    if docker buildx imagetools inspect hub.wust.edu.cn/intellect/intellect-webui:0.8.18 >/dev/null 2>&1; then
      echo "HARBOR: webui:0.8.18 EXISTS" >> "$OUT"
      cd /Users/simon/project/intellect-webui && ci/tag-release.sh --clear >> "$OUT" 2>&1
    else
      echo "HARBOR: webui:0.8.18 NOT FOUND (构建失败或未推)" >> "$OUT"
    fi
    exit 0
  fi
  sleep 60
done
echo "TIMEOUT" >> "$OUT"
