import json
from web3 import Web3
from decimal import Decimal

# =================配置区域=================
# 代理设置
USE_PROXY = False  # 是否使用代理（True: 使用, False: 不使用）
PROXY_URL = "http://127.0.0.1:7890"  # 代理地址（如果 USE_PROXY=True）

# 免费公共 RPC 节点:
RPC_URL_CLOUDFLARE = "https://cloudflare-eth.com"
RPC_URL_LLAMA = "https://eth.llamarpc.com"
RPC_URL_PUBLICNODE = "https://ethereum.publicnode.com"
RPC_URL_1RPC = "https://1rpc.io/eth"
# 带 API Key 的专业节点:
RPC_URL_ALCHEMY = "https://eth-mainnet.g.alchemy.com/v2/YOUR_API_KEY"  # Alchemy: https://www.alchemy.com/
RPC_URL_INFURA = "https://mainnet.infura.io/v3/YOUR_API_KEY"           # Infura: https://infura.io/

# 选择要使用的 RPC URL，如RPC_URL_PUBLICNODE
RPC_URL = RPC_URL_PUBLICNODE

# 测试用例配置
TEST_CASE_1 = "0x7fdee03ffb227454946852b815b6b86d38e77e6190985c1816b41a8a7b790ea0"
TEST_CASE_2 = "0xdc090d22f2f05a21fa914e60353b313d0cc43f8e896e6316da69b0a43982a48f"
TEST_CASE_3 = "0xccd01ee496123900cba45b45fa6a15b87f89b7ef64be154c2cc9c46d464c4266"

# 选择要测试的用例（修改为 TEST_CASE_1, TEST_CASE_2 或 TEST_CASE_3）
SELECT_TEST_CASE = TEST_CASE_1

# ERC20 代币标准接口 (查询精度和符号)
ERC20_ABI = [
    {"constant": True, "inputs": [], "name": "decimals", "outputs": [{"name": "", "type": "uint8"}], "type": "function"},
    {"constant": True, "inputs": [], "name": "symbol", "outputs": [{"name": "", "type": "string"}], "type": "function"}
]

# Uniswap V3 Pool 接口 (只包含 token0, token1 和 Swap 事件)
POOL_ABI = [
    {"constant": True, "inputs": [], "name": "token0", "outputs": [{"name": "", "type": "address"}], "type": "function"},
    {"constant": True, "inputs": [], "name": "token1", "outputs": [{"name": "", "type": "address"}], "type": "function"},
    {
        "anonymous": False,
        "inputs": [
            {"indexed": True, "name": "sender", "type": "address"},
            {"indexed": True, "name": "recipient", "type": "address"},
            {"indexed": False, "name": "amount0", "type": "int256"},
            {"indexed": False, "name": "amount1", "type": "int256"},
            {"indexed": False, "name": "sqrtPriceX96", "type": "uint160"},
            {"indexed": False, "name": "liquidity", "type": "uint128"},
            {"indexed": False, "name": "tick", "type": "int24"}
        ],
        "name": "Swap",
        "type": "event"
    }
]

class UniswapV3Decoder:
    def __init__(self, rpc_url):
        # 配置请求参数
        request_kwargs = {"timeout": 60}  # 超时时间设长一点，防止网络慢断开
        
        # 如果启用代理，添加代理配置
        if USE_PROXY:
            request_kwargs["proxies"] = {
                "https": PROXY_URL,
                "http": PROXY_URL
            }

        # 连接到以太坊节点
        self.w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs=request_kwargs))

        # 检查连接状态
        try:
            # 尝试获取最新区块号来验证连接
            self.w3.eth.block_number
        except Exception as e:
            print(f"连接报错详情: {e}")
            raise Exception("无法连接到 RPC 节点，请检查 URL 和 代理设置")
        
        # 缓存 Token 信息
        self.token_cache = {}

    def get_token_info(self, token_address):
        """获取代币的符号和精度"""
        if token_address in self.token_cache:
            return self.token_cache[token_address]
        
        try:
            contract = self.w3.eth.contract(address=token_address, abi=ERC20_ABI)
            symbol = contract.functions.symbol().call()
            decimals = contract.functions.decimals().call()
            self.token_cache[token_address] = {'symbol': symbol, 'decimals': decimals}
            return self.token_cache[token_address]
        except Exception as e:
            return {'symbol': 'UNKNOWN', 'decimals': 18}

    def decode_transaction(self, tx_hash):
        print(f"正在分析交易: {tx_hash} ...")
        
        # 1. 获取交易回执 (Receipt) - 包含 Logs
        try:
            receipt = self.w3.eth.get_transaction_receipt(tx_hash)
            # 获取发起这笔交易的人 (Sender)
            tx_details = self.w3.eth.get_transaction(tx_hash)
            sender_address = tx_details['from']
        except Exception as e:
            return {"error": f"交易获取失败: {str(e)}"}

        # 2. 准备解析工具
        # 我们创建一个临时的 Contract 对象来帮助解析 Logs
        # 这里用地址 0x0 只是为了实例化 Contract 对象，用来通过 event 过滤日志
        temp_contract = self.w3.eth.contract(abi=POOL_ABI)
        
        decoded_swaps = []

        # 3. 遍历日志，寻找 Uniswap V3 Swap 事件
        # Swap Event Signature Topic 0: 
        # 0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67
        swap_topic = self.w3.keccak(text="Swap(address,address,int256,int256,uint160,uint128,int24)").hex()

        for log in receipt['logs']:
            # 检查 topics 是否存在且第一个 topic 匹配 Swap 事件
            if len(log['topics']) > 0 and log['topics'][0].hex() == swap_topic:
                
                # 4. 解析日志数据
                try:
                    # 使用 web3 的 process_log 自动解码 hex 数据
                    parsed_log = temp_contract.events.Swap().process_log(log)
                    args = parsed_log['args']
                    
                    pool_address = log['address']
                    
                    # 5. 获取 Pool 的 Token 信息
                    # 直接调用 Pool 合约查询 token0 和 token1
                    pool_contract = self.w3.eth.contract(address=pool_address, abi=POOL_ABI)
                    token0_addr = pool_contract.functions.token0().call()
                    token1_addr = pool_contract.functions.token1().call()
                    
                    token0_info = self.get_token_info(token0_addr)
                    token1_info = self.get_token_info(token1_addr)

                    # 6. 处理金额 (核心逻辑)
                    # amount0 > 0: 用户输入 Token0, 池子增加 Token0
                    # amount0 < 0: 用户得到 Token0, 池子减少 Token0
                    raw_amount0 = args['amount0']
                    raw_amount1 = args['amount1']

                    # 确定方向
                    if raw_amount0 > 0:
                        token_in_addr = token0_addr
                        token_in_symbol = token0_info['symbol']
                        amount_in = Decimal(raw_amount0) / Decimal(10 ** token0_info['decimals'])
                        
                        token_out_addr = token1_addr
                        token_out_symbol = token1_info['symbol']
                        amount_out = Decimal(abs(raw_amount1)) / Decimal(10 ** token1_info['decimals'])
                    else:
                        token_in_addr = token1_addr
                        token_in_symbol = token1_info['symbol']
                        amount_in = Decimal(raw_amount1) / Decimal(10 ** token1_info['decimals'])
                        
                        token_out_addr = token0_addr
                        token_out_symbol = token0_info['symbol']
                        amount_out = Decimal(abs(raw_amount0)) / Decimal(10 ** token0_info['decimals'])

                    # 组装 JSON 对象
                    swap_data = {
                        "Sender": sender_address, # 发起交易的钱包
                        "Recipient": args['recipient'], # 接收代币的地址 (可能是用户，也可能是路由合约)
                        "Pool Address": pool_address,
                        "Token In": {
                            "Symbol": token_in_symbol,
                            "Address": token_in_addr,
                            "Amount": float(amount_in) # 转为 float 方便 JSON 阅读
                        },
                        "Token Out": {
                            "Symbol": token_out_symbol,
                            "Address": token_out_addr,
                            "Amount": float(amount_out)
                        }
                    }
                    decoded_swaps.append(swap_data)

                except Exception as e:
                    print(f"解析日志出错: {e}")
                    continue

        if not decoded_swaps:
            return {"message": "未在该交易中发现 Uniswap V3 Swap 事件"}
            
        # 如果一笔交易包含多个 Swap (比如 路由: A->B->C)，会返回列表
        # 面试题通常只需要关注主要的一个，或者全部返回。这里我们返回列表结构。
        return {"Transaction Hash": tx_hash, "Swaps": decoded_swaps}

# =================测试执行区域=================
if __name__ == "__main__":
    if "YOUR_API_KEY" in RPC_URL:
        print("请先在配置区域填入有效的 RPC URL！")
    else:
        decoder = UniswapV3Decoder(RPC_URL)
        
        # 识别是哪个测试用例
        case_name = "未知"
        if SELECT_TEST_CASE == TEST_CASE_1:
            case_name = "测试用例 1 (USDC -> WETH)"
        elif SELECT_TEST_CASE == TEST_CASE_2:
            case_name = "测试用例 2 (PEPE -> WETH)"
        elif SELECT_TEST_CASE == TEST_CASE_3:
            case_name = "测试用例 3 (LINK -> WETH)"
        
        print(f"\n执行 {case_name}")
        result = decoder.decode_transaction(SELECT_TEST_CASE)
        print(json.dumps(result, indent=4))