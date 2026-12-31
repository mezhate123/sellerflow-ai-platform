// 本地试运行样例, 运营可以一键填入后查看真实 AI 生成和审核流程.
import type { CreateTaskInput } from "./types";

/** 与仓库 examples/thermos_bottle.json 内容一致的测试商品资料. */
export const THERMOS_SAMPLE: Pick<
  CreateTaskInput,
  "sku" | "product_name" | "source_text" | "target_marketplace"
> = {
  sku: "BTL-500-BLK",
  product_name: "500ml Double Wall Stainless Steel Vacuum Insulated Bottle",
  target_marketplace: "amazon_us",
  source_text:
    "品牌：ExampleBrand\n商品名称：500ml双层不锈钢真空保温杯\n颜色：哑光黑\n容量：500ml（约17oz）\n材质：内胆为316不锈钢，外壳为304不锈钢，杯盖为食品级PP，密封圈为食品级硅胶\n尺寸：杯身直径约7.2cm，高约22.5cm\n净重：约320g\n结构特点：旋拧式杯盖，宽口设计\n包装清单：未提供\n认证资料：供应商尚未提供检测证书，上架前需要确认平台和类目要求",
};
