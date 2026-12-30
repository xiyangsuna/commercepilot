// 批 3b 巨型文件拆分：ListingMaterials 的纯数据常量（无 JSX）。
export const FREIGHT_MODES = [
  { value: 'free_shipping', label: '包邮' },
  { value: 'per_item', label: '按件计费' },
  { value: 'per_weight', label: '按重量计费' },
  { value: 'template', label: '运费模板' },
];
export const SHIP_WITHIN = [
  { value: '24h', label: '24 小时内发货' },
  { value: '48h', label: '48 小时内发货' },
  { value: '72h', label: '72 小时内发货' },
  { value: 'presale', label: '预售（下单后约定时间）' },
];
export const CHANNEL_STATUSES = [
  { value: 'draft', label: '草稿' },
  { value: 'ready', label: '待发布' },
  { value: 'skip', label: '本渠道不上架' },
];
