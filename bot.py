from database import Database

# Initialize database
db = Database()
import asyncio
import logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, ContextTypes, CallbackQueryHandler, MessageHandler, filters
from solana.rpc.async_api import AsyncClient
from solders.pubkey import Pubkey
from solders.signature import Signature
import json
from datetime import datetime
import aiohttp
import base58
import struct

# Configuration
TELEGRAM_BOT_TOKEN = "8470561044:AAFDj70uLoub-HvMdIz1KDrQ2hok4DaTZ8g"
# Admin chat ID (replace with YOUR Telegram chat ID)
ADMIN_CHAT_ID = 8178008096  # We'll get this later
SOLANA_RPC_URL = "https://quaint-ultra-ensemble.solana-mainnet.quiknode.pro/cb4c8f6ea5795503dd75b419c904e5d73f9579e1/"  # Upgrade to QuickNode/Helius recommended

# Initialize Solana client
solana_client = AsyncClient(SOLANA_RPC_URL)

# Storage for tracked wallets (use database in production like SQLite or PostgreSQL)
tracked_wallets = {}  # {chat_id: {wallet_address: {nickname, last_signature}}}
user_settings = {}  # {chat_id: {notifications_enabled: bool, min_liquidity: float}}

# Setup logging
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Important Solana Program IDs
TOKEN_PROGRAM_ID = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
ASSOCIATED_TOKEN_PROGRAM = "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL"
METAPLEX_PROGRAM = "metaqbxxUerdq28cj1RbAWkYQm3ybzjb6a8bt518x1s"
RAYDIUM_PROGRAM = "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8"
PUMP_FUN_PROGRAM = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"  # pump.fun

# DEX Program IDs for liquidity detection
DEX_PROGRAMS = {
    "Raydium": "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8",
    "Orca": "9W959DqEETiGZocYWCQPaJ6sBmUzgfxXfqGeTEdp3aQP",
    "Jupiter": "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4",
}


class TokenAnalyzer:
    """Analyzes token characteristics for potential risks"""

    @staticmethod
    async def check_token_supply(mint_address):
        """Get token supply information"""
        try:
            pubkey = Pubkey.from_string(mint_address)
            supply_response = await solana_client.get_token_supply(pubkey)
            if supply_response.value:
                return {
                    'supply': float(supply_response.value.amount) / (10 ** supply_response.value.decimals),
                    'decimals': supply_response.value.decimals
                }
        except Exception as e:
            logger.error(f"Error getting token supply: {e}")
        return None

    @staticmethod
    async def check_mint_authority(mint_address):
        """Check if mint authority is renounced (good sign)"""
        try:
            pubkey = Pubkey.from_string(mint_address)
            account_info = await solana_client.get_account_info(pubkey)

            if account_info.value:
                data = account_info.value.data
                # Parse mint account data
                # Mint authority is at bytes 4-36 (after coption + supply)
                if len(data) >= 36:
                    mint_authority_bytes = data[4:36]
                    # Check if all zeros (renounced)
                    if all(b == 0 for b in mint_authority_bytes):
                        return "✅ RENOUNCED"
                    else:
                        return "⚠️ NOT RENOUNCED"
        except Exception as e:
            logger.error(f"Error checking mint authority: {e}")
        return "❓ UNKNOWN"

    @staticmethod
    async def check_freeze_authority(mint_address):
        """Check if freeze authority is renounced"""
        try:
            pubkey = Pubkey.from_string(mint_address)
            account_info = await solana_client.get_account_info(pubkey)

            if account_info.value:
                data = account_info.value.data
                # Freeze authority check (bytes 36-68)
                if len(data) >= 68:
                    freeze_authority_bytes = data[36:68]
                    if all(b == 0 for b in freeze_authority_bytes):
                        return "✅ RENOUNCED"
                    else:
                        return "⚠️ NOT RENOUNCED"
        except Exception as e:
            logger.error(f"Error checking freeze authority: {e}")
        return "❓ UNKNOWN"

    @staticmethod
    async def get_holder_count(mint_address):
        """Get number of token holders"""
        try:
            pubkey = Pubkey.from_string(mint_address)
            response = await solana_client.get_token_largest_accounts(pubkey)
            if response.value:
                return len(response.value)
        except Exception as e:
            logger.error(f"Error getting holder count: {e}")
        return 0

    @staticmethod
    async def check_liquidity_pools(mint_address):
        """Check if token has liquidity on DEXs"""
        pools_found = []

        # This is simplified - in production you'd query DEX programs directly
        # For now, we'll check if the token appears in any recent transactions
        try:
            pubkey = Pubkey.from_string(mint_address)
            # Check for liquidity by looking at token account holders
            response = await solana_client.get_token_largest_accounts(pubkey)

            if response.value and len(response.value) > 0:
                # If there are multiple large holders, likely has liquidity
                if len(response.value) >= 3:
                    pools_found.append("Liquidity Detected")
        except Exception as e:
            logger.error(f"Error checking liquidity: {e}")

        return pools_found


class SolanaWalletMonitor:
    """Main monitoring class for tracking wallet activities"""

    def __init__(self, application):
        self.application = application
        self.monitoring = False
        self.analyzer = TokenAnalyzer()

    async def start_monitoring(self):
        """Start monitoring all tracked wallets"""
        self.monitoring = True
        logger.info("🚀 Starting wallet monitoring...")

        while self.monitoring:
            try:
                await self.check_all_wallets()
                await asyncio.sleep(10)  # Check every 10 seconds
            except Exception as e:
                logger.error(f"Monitoring error: {e}")
                await asyncio.sleep(20)

    async def check_all_wallets(self):
        """Check all tracked wallets for new transactions"""
        # Load wallets from database
        tracked_wallets = db.get_all_tracked_wallets()

        for chat_id, wallets in tracked_wallets.items():
            for address, data in wallets.items():
                try:
                    await self.check_wallet_activity(chat_id, address, data)
                except Exception as e:
                    logger.error(f"Error checking wallet {address}: {e}")

    async def check_wallet_activity(self, chat_id, address, data):
        """Check a single wallet for new activity"""
        try:
            pubkey = Pubkey.from_string(address)

            # Get recent signatures (transactions)
            response = await solana_client.get_signatures_for_address(
                pubkey,
                limit=20  # Check last 20 transactions
            )

            if not response.value:
                logger.info(f"No transactions found for {address}")
                return

            signatures = response.value
            last_sig = data.get('last_signature')
            new_transactions = []

            # Collect new transactions
            for sig_info in signatures:
                sig = str(sig_info.signature)

                # Stop if we've reached the last processed signature
                if last_sig and sig == last_sig:
                    break

                new_transactions.append(sig_info)

            # Process new transactions (oldest first)
            if new_transactions:
                logger.info(f"Found {len(new_transactions)} new transactions for {data['nickname']}")
                for sig_info in reversed(new_transactions):
                    await self.analyze_transaction(chat_id, address, sig_info, data['nickname'])

            # Update last signature
            if signatures:
                new_sig = str(signatures[0].signature)
                data['last_signature'] = new_sig
                db.update_last_signature(chat_id, address, new_sig)

        except Exception as e:
            logger.error(f"Error in check_wallet_activity for {address}: {e}")

    async def analyze_transaction(self, chat_id, wallet_address, sig_info, nickname):
        """Analyze a transaction for token creation/minting/liquidity"""
        try:
            sig = sig_info.signature

            # Get full transaction details
            tx_response = await solana_client.get_transaction(
                sig,
                max_supported_transaction_version=0,
                encoding="jsonParsed"
            )

            if not tx_response.value:
                return

            tx = tx_response.value

            # Check if transaction was successful
            if tx.transaction.meta.err:
                return

            # Process the transaction
            await self.process_transaction_details(
                chat_id, wallet_address, nickname, sig, tx
            )

        except Exception as e:
            logger.error(f"Error analyzing transaction: {e}")

    async def process_transaction_details(self, chat_id, wallet_address, nickname, sig, tx):
        """Process transaction details and send detailed notifications"""
        try:
            # Parse account keys
            account_keys = []
            if hasattr(tx.transaction.transaction.message, 'account_keys'):
                account_keys = [str(key) for key in tx.transaction.transaction.message.account_keys]

            # Track found tokens and their details
            token_mints = []
            tx_types = []
            liquidity_added = False

            # Parse instructions
            instructions = tx.transaction.transaction.message.instructions

            for instruction in instructions:
                # Handle parsed instructions
                if hasattr(instruction, 'parsed'):
                    parsed = instruction.parsed
                    program = str(instruction.program)

                    # SPL Token Program instructions
                    if program == "spl-token":
                        ix_type = parsed.get('type', '')

                        # Token Initialization
                        if ix_type == 'initializeMint' or ix_type == 'initializeMint2':
                            mint_address = parsed['info'].get('mint', 'Unknown')
                            decimals = parsed['info'].get('decimals', 9)

                            token_mints.append({
                                'mint': mint_address,
                                'decimals': decimals,
                                'type': 'NEW_TOKEN'
                            })
                            tx_types.append('TOKEN_CREATION')

                        # Minting tokens
                        elif ix_type == 'mintTo':
                            mint_address = parsed['info'].get('mint', 'Unknown')
                            amount = parsed['info'].get('amount', '0')

                            token_mints.append({
                                'mint': mint_address,
                                'amount': amount,
                                'type': 'MINT'
                            })
                            tx_types.append('TOKEN_MINT')

                # Check for DEX interactions (unparsed instructions)
                else:
                    program_id_index = instruction.program_id_index
                    if program_id_index < len(account_keys):
                        program_id = account_keys[program_id_index]

                        # Check if interacting with known DEX
                        for dex_name, dex_program in DEX_PROGRAMS.items():
                            if program_id == dex_program:
                                tx_types.append(f'DEX_{dex_name.upper()}')
                                liquidity_added = True

            # Send notifications for found activities
            if token_mints or liquidity_added:
                await self.send_detailed_notification(
                    chat_id, wallet_address, nickname, sig,
                    token_mints, tx_types, liquidity_added
                )

        except Exception as e:
            logger.error(f"Error processing transaction details: {e}")

    async def send_detailed_notification(self, chat_id, wallet_address, nickname,
                                         sig, token_mints, tx_types, liquidity_added):
        """Send a detailed notification with token analysis"""
        try:
            message_lines = []

            # Header based on activity type
            if 'TOKEN_CREATION' in tx_types:
                message_lines.append("🎉 *NEW TOKEN CREATED!*")
            elif 'TOKEN_MINT' in tx_types:
                message_lines.append("💰 *TOKEN MINTED*")
            elif liquidity_added:
                message_lines.append("💧 *LIQUIDITY ADDED*")

            message_lines.append("")
            message_lines.append(f"👤 *Dev Wallet:* {nickname}")
            message_lines.append(f"📍 `{wallet_address}`")
            message_lines.append("")

            # Process each token found
            for token_info in token_mints:
                mint_address = token_info['mint']

                if token_info['type'] == 'NEW_TOKEN':
                    message_lines.append(f"🪙 *CONTRACT ADDRESS (CA):*")
                    message_lines.append(f"`{mint_address}`")
                    message_lines.append("")

                    # Analyze token for safety
                    message_lines.append("🔍 *Token Analysis:*")

                    # Check mint authority
                    mint_auth = await self.analyzer.check_mint_authority(mint_address)
                    message_lines.append(f"Mint Authority: {mint_auth}")

                    # Check freeze authority
                    freeze_auth = await self.analyzer.check_freeze_authority(mint_address)
                    message_lines.append(f"Freeze Authority: {freeze_auth}")

                    # Get supply info
                    supply_info = await self.analyzer.check_token_supply(mint_address)
                    if supply_info:
                        message_lines.append(f"Total Supply: {supply_info['supply']:,.0f}")
                        message_lines.append(f"Decimals: {supply_info['decimals']}")

                    # Check for liquidity
                    pools = await self.analyzer.check_liquidity_pools(mint_address)
                    if pools:
                        message_lines.append(f"💧 Liquidity: {', '.join(pools)}")
                    else:
                        message_lines.append("💧 Liquidity: None detected yet")

                    message_lines.append("")
                    message_lines.append("🔗 *Quick Links:*")
                    message_lines.append(f"[Solscan](https://solscan.io/token/{mint_address}) | "
                                         f"[Birdeye](https://birdeye.so/token/{mint_address}) | "
                                         f"[DexScreener](https://dexscreener.com/solana/{mint_address})")

                elif token_info['type'] == 'MINT':
                    message_lines.append(f"💰 Minted to: `{mint_address}`")
                    message_lines.append(f"Amount: {token_info['amount']}")

            # Add DEX information
            if liquidity_added:
                message_lines.append("")
                message_lines.append("💧 *Liquidity Pool Detected!*")
                dex_types = [t for t in tx_types if t.startswith('DEX_')]
                if dex_types:
                    message_lines.append(f"DEX: {dex_types[0].replace('DEX_', '')}")

            # Risk assessment
            message_lines.append("")
            risk_level = await self.assess_risk(token_mints)
            message_lines.append(f"⚠️ *Risk Level:* {risk_level}")

            # Transaction link
            message_lines.append("")
            message_lines.append(f"📋 [View Transaction](https://solscan.io/tx/{sig})")
            message_lines.append(f"⏰ {datetime.now().strftime('%Y-%m-%d %H:%M:%S UTC')}")

            # Send notification
            message = "\n".join(message_lines)
            await self.application.bot.send_message(
                chat_id=chat_id,
                text=message,
                parse_mode='Markdown',
                disable_web_page_preview=True
            )

        except Exception as e:
            logger.error(f"Error sending notification: {e}")

    async def assess_risk(self, token_mints):
        """Assess risk level based on token characteristics"""
        risk_score = 0

        for token_info in token_mints:
            if token_info['type'] == 'NEW_TOKEN':
                mint_address = token_info['mint']

                # Check authorities
                mint_auth = await self.analyzer.check_mint_authority(mint_address)
                freeze_auth = await self.analyzer.check_freeze_authority(mint_address)

                if "NOT RENOUNCED" in mint_auth:
                    risk_score += 2
                if "NOT RENOUNCED" in freeze_auth:
                    risk_score += 2

                # Check liquidity
                pools = await self.analyzer.check_liquidity_pools(mint_address)
                if not pools:
                    risk_score += 1

        if risk_score >= 4:
            return "🔴 HIGH (Potential Rug)"
        elif risk_score >= 2:
            return "🟡 MEDIUM (Be Careful)"
        else:
            return "🟢 LOW (Looks Safe)"


# Command Handlers
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Start command - show main menu"""
    keyboard = [
        [InlineKeyboardButton("➕ Add Wallet", callback_data='add_wallet')],
        [InlineKeyboardButton("📋 List Wallets", callback_data='list_wallets')],
        [InlineKeyboardButton("⚙️ Settings", callback_data='settings')],
        [InlineKeyboardButton("ℹ️ Help", callback_data='help')]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    welcome_text = """
🚀 *Advanced Solana Meme Token Tracker*

Track dev wallets and get instant alerts for:
• 🪙 New token creation (with CA)
• 💰 Token minting events
• 💧 Liquidity pool additions
• 🔍 Automatic risk analysis
• ⚠️ Rug pull warnings

*What makes this special:*
✅ Contract Address (CA) extracted instantly
✅ Authority checks (mint/freeze)
✅ Liquidity detection across DEXs
✅ Risk scoring system
✅ Multi-wallet tracking

Use the buttons below to get started!
    """

    await update.message.reply_text(
        welcome_text,
        parse_mode='Markdown',
        reply_markup=reply_markup
    )


async def add_wallet_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Start the add wallet process"""
    # Handle both button clicks and direct commands
    if update.callback_query:
        await update.callback_query.answer()
        message = update.callback_query.message
    else:
        message = update.message

    context.user_data['waiting_for_wallet'] = True

    await message.reply_text(
        "📝 *Add a Developer Wallet*\n\n"
        "Send me the wallet info in this format:\n"
        "`WalletAddress Nickname`\n\n"
        "*Example:*\n"
        "`DYw8jCTfwHNRJhhmFcbXvVDTqWMEVFBX6ZKUmG5CNSKK MyFavDev`\n\n"
        "💡 Tip: Use a memorable nickname!",
        parse_mode='Markdown'
    )


async def handle_wallet_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle wallet address input from user"""
    if not context.user_data.get('waiting_for_wallet'):
        return

    chat_id = update.effective_chat.id
    text = update.message.text.strip()

    # Parse input
    parts = text.split(maxsplit=1)

    if len(parts) < 2:
        await update.message.reply_text(
            "❌ Invalid format!\n\n"
            "Please use: `WalletAddress Nickname`",
            parse_mode='Markdown'
        )
        return

    address = parts[0]
    nickname = parts[1]

    # Validate Solana address format
    try:
        Pubkey.from_string(address)
    except:
        await update.message.reply_text(
            "❌ Invalid Solana wallet address!\n\n"
            "Please check the address and try again."
        )
        return

    # Add user to database
    user = update.effective_user
    db.add_user(chat_id, user.username, user.first_name)

    # Add wallet to database
    if db.add_wallet(chat_id, address, nickname):
        context.user_data['waiting_for_wallet'] = False

        await update.message.reply_text(
            f"✅ *Wallet Added Successfully!*\n\n"
            f"👤 Nickname: {nickname}\n"
            f"📍 Address: `{address}`\n\n"
            f"🔔 You'll now receive notifications for:\n"
            f"• Token creations (with CA)\n"
            f"• Minting events\n"
            f"• Liquidity additions\n"
            f"• Risk assessments",
            parse_mode='Markdown'
        )
    else:
        await update.message.reply_text(
            "❌ This wallet is already being tracked!"
        )


async def list_wallets(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """List all tracked wallets"""
    if update.callback_query:
        await update.callback_query.answer()
        message = update.callback_query.message
    else:
        message = update.message

    chat_id = update.effective_chat.id

    # Get wallets from database
    wallets = db.get_user_wallets(chat_id)

    if not wallets:
        await message.reply_text(
            "📭 *No wallets tracked yet!*\n\n"
            "Click the button below to add your first wallet.",
            parse_mode='Markdown',
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("➕ Add Wallet", callback_data='add_wallet')
            ]])
        )
        return

    message_lines = ["📋 *Your Tracked Wallets:*\n"]

    for i, (address, data) in enumerate(wallets.items(), 1):
        message_lines.append(f"{i}. *{data['nickname']}*")
        message_lines.append(f"   `{address[:8]}...{address[-8:]}`")
        message_lines.append(f"   Added: {data['added_at'][:10]}\n")

    keyboard = [
        [InlineKeyboardButton("➕ Add Another", callback_data='add_wallet')],
        [InlineKeyboardButton("🗑️ Remove Wallet", callback_data='remove_wallet')],
        [InlineKeyboardButton("« Back to Menu", callback_data='back_to_main')]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await message.reply_text(
        "\n".join(message_lines),
        parse_mode='Markdown',
        reply_markup=reply_markup
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show detailed help"""
    if update.callback_query:
        await update.callback_query.answer()
        message = update.callback_query.message
    else:
        message = update.message

    help_text = """
📖 *Complete Guide*

*Commands:*
/start - Main menu
/add - Add a wallet to track
/list - View tracked wallets
/remove - Remove a wallet
/help - Show this guide

*What Gets Tracked:*
🪙 *Token Creation* - Get CA instantly
💰 *Token Minting* - Track supply changes
💧 *Liquidity Pools* - DEX deployment alerts
🔍 *Risk Analysis* - Automatic safety checks

*Understanding Alerts:*

When a token is created, you'll see:
• Contract Address (CA) - for trading
• Mint Authority status
• Freeze Authority status
• Supply information
• Liquidity status
• Risk level assessment

*Risk Levels:*
🟢 LOW - Authorities renounced, looks safe
🟡 MEDIUM - Some concerns, research first
🔴 HIGH - Major red flags, likely rug

*Pro Tips:*
• Track multiple dev wallets
• Check CA on DexScreener/Birdeye
• Wait for liquidity before buying
• Green lights = safer bets
• Use proper position sizing

*Support:*
Found a bug? Have suggestions?
Contact: @YourSupport
    """

    await message.reply_text(help_text, parse_mode='Markdown')


async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle all button clicks"""
    query = update.callback_query
    await query.answer()  # Always acknowledge the button press

    if query.data == 'add_wallet':
        await add_wallet_start(update, context)
    elif query.data == 'list_wallets':
        await list_wallets(update, context)
    elif query.data == 'help':
        await help_command(update, context)
    elif query.data == 'settings':
        await show_settings(update, context)
    elif query.data == 'remove_wallet':
        await remove_wallet_start(update, context)


async def show_settings(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show settings menu"""
    await update.callback_query.answer()

    chat_id = update.effective_chat.id
    settings = user_settings.get(chat_id, {'notifications': True})

    notif_status = "🔔 ON" if settings.get('notifications', True) else "🔕 OFF"

    keyboard = [
        [InlineKeyboardButton(f"Notifications: {notif_status}", callback_data='toggle_notif')],
        [InlineKeyboardButton("« Back to Main Menu", callback_data='back_to_main')]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await update.callback_query.message.reply_text(
        "⚙️ *Settings*\n\nConfigure your bot preferences:",
        parse_mode='Markdown',
        reply_markup=reply_markup
    )


async def remove_wallet_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Start wallet removal process"""
    await update.callback_query.answer()

    chat_id = update.effective_chat.id

    wallets = db.get_user_wallets(chat_id)

    if not wallets:
        await update.callback_query.message.reply_text(
            "❌ No wallets to remove!",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("« Back", callback_data='list_wallets')
            ]])
        )
        return

    # Create buttons for each wallet
    keyboard = []
    for address, data in wallets.items():
        short_addr = f"{address[:4]}...{address[-4:]}"
        keyboard.append([
            InlineKeyboardButton(
                f"🗑️ {data['nickname']} ({short_addr})",
                callback_data=f'remove_{address[:8]}'
            )
        ])

    keyboard.append([InlineKeyboardButton("« Cancel", callback_data='list_wallets')])
    reply_markup = InlineKeyboardMarkup(keyboard)

    await update.callback_query.message.reply_text(
        "🗑️ *Remove Wallet*\n\nSelect a wallet to stop tracking:",
        parse_mode='Markdown',
        reply_markup=reply_markup
    )

async def confirm_remove_wallet(update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Remove a wallet from tracking"""
        query = update.callback_query
        chat_id = update.effective_chat.id

        wallet_prefix = query.data.replace('remove_', '')

        # Get user's wallets from database
        wallets = db.get_user_wallets(chat_id)

        removed = False
        removed_nickname = ""

        for address in wallets.keys():
            if address.startswith(wallet_prefix):
                removed_nickname = wallets[address]['nickname']
                db.remove_wallet(chat_id, address)
                removed = True
                break

        if removed:
            await query.message.reply_text(
                f"✅ *Wallet Removed*\n\n"
                f"Stopped tracking: {removed_nickname}\n\n"
                f"You won't receive notifications for this wallet anymore.",
                parse_mode='Markdown',
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("« Back to List", callback_data='list_wallets')
                ]])
            )
        else:
            await query.message.reply_text("❌ Wallet not found!")


async def post_init(application: Application):
    """Initialize monitoring after bot starts"""
    monitor = SolanaWalletMonitor(application)
    asyncio.create_task(monitor.start_monitoring())
    logger.info("✅ Monitoring system initialized")


async def admin_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Admin command to see statistics"""
    chat_id = update.effective_chat.id

    # If ADMIN_CHAT_ID is not set, show the chat ID
    if ADMIN_CHAT_ID is None:
        await update.message.reply_text(
            f"🔧 Your chat ID is: `{chat_id}`\n\n"
            f"Add this to bot.py:\n"
            f"`ADMIN_CHAT_ID = {chat_id}`",
            parse_mode='Markdown'
        )
        return

    if chat_id != ADMIN_CHAT_ID:
        return  # Only admin can use this

    stats = db.get_statistics()

    message = f"""
📊 *BOT STATISTICS*

👥 Total Users: {stats['total_users']}
🪙 Total Wallets: {stats['total_wallets']}
📨 Notifications Sent: {stats['total_notifications']}

🔥 *Most Popular Wallets:*
"""

    for wallet, nickname, count in stats['popular_wallets'][:5]:
        message += f"\n• {nickname}: {count} users"

    await update.message.reply_text(message, parse_mode='Markdown')

def main():
    """Main function to start the bot"""
    # Create application with extended timeouts
    application = (
        Application.builder()
        .token(TELEGRAM_BOT_TOKEN)
        .connect_timeout(30.0)
        .read_timeout(30.0)
        .write_timeout(30.0)
        .pool_timeout(30.0)
        .post_init(post_init)
        .build()
    )

    # Add handlers
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("adminstats", admin_stats))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("add", add_wallet_start))
    application.add_handler(CommandHandler("list", lambda u, c: list_wallets(u, c)))
    application.add_handler(CallbackQueryHandler(button_callback))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_wallet_input))

    # Start the bot
    logger.info("🚀 Bot starting...")
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == '__main__':
    main()