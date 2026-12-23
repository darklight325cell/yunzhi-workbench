# 校园越野避障离线 CLI 示例

配合仓库内提供的校区 OSM 路网 `_droid/osm_big.xml`，可通过一条命令行直接离线生成 2km 建筑/水体避障轨迹与多日纵向序列（**默认严格不联网、不上传**）：

```bash
python deliverable/07-服务端伪造上报/yz_run.py --offline \
  --osm-xml _droid/osm_big.xml \
  --fence-geojson deliverable/07-服务端伪造上报/examples/campus_xc_fence.geojson \
  --points "117.209729,31.772317;117.211008,31.772021;117.212034,31.774222;117.211321,31.774904" \
  --card-range 25 \
  --device-profile honor_kirin \
  --preview deliverable/07-服务端伪造上报/osm_route_preview.geojson \
  --seed 42
```

- 如需验证顺序打卡（`T4`），可追加 `--ra-type T4`。
- 如需指定校园内任意起点并沿 OSM 道路 0 穿障汇入闭环，可追加 `--start-point "117.20815,31.77265"`（或在图形化工作台 `studio.html` 高德卫星/OSM 地图上直接拖拽绿色「始」图标）。
- 如需批量生成跨日防重放（`Fréchet >= 10m`）轨迹，可用 `--series-preview <out_dir> --series-count 4`。
- 可选 `--device-profile`：`honor_kirin`（默认）、`xiaomi_snapdragon`、`huawei_harmony`、`bbk_dimensity`。
