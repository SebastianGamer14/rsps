import socket
import threading
import time
import logging
import sys

from player_manager import PlayerManager 
from game_logic.item.item import Item

# Configure basic logging
logging.basicConfig(
    level=logging.DEBUG, 
    format='%(asctime)s,%(msecs)03d - %(levelname)s - %(name)s - %(message)s', 
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger(__name__)


class GameServer(threading.Thread):
    CYCLE_TIME_MS = 600
    SERVER_EXPERIENCE_RATE = 5
    server_port = 43594
    shutdown_server = False 
    _shutdown_acceptor_loop = False 
    player_manager_instance = None 

    def __init__(self, port=43594):
        super().__init__(name="ClientAcceptorThread", daemon=True)
        GameServer.server_port = port
        self.server_socket = None

        if GameServer.player_manager_instance is None:
            GameServer.player_manager_instance = PlayerManager(server_instance_ref=self)
        logger.info("GameServer acceptor thread initialized.")

    def run(self):
        global conn, addr, client_ip, client_port
        try:
            GameServer._shutdown_acceptor_loop = False
            try:
                display_host_ip = socket.gethostbyname(socket.gethostname())
            except socket.gaierror:
                display_host_ip = "127.0.0.1" # Fallback if hostname not resolvable
            
            self.server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            
            try:
                self.server_socket.bind(('', GameServer.server_port))
            except socket.error as bind_error:
                logger.error(f"Unable to bind listener on port {GameServer.server_port}. Error: {bind_error}")
                GameServer.shutdown_server = True
                return 
            
            self.server_socket.listen(10) # Listen for up to 10 queued connections
            actual_port = self.server_socket.getsockname()[1]
            logger.info(f"Client acceptor started on {display_host_ip}:{actual_port} (Listening on 0.0.0.0:{actual_port})")

            while not GameServer._shutdown_acceptor_loop:
                try:
                    self.server_socket.settimeout(1.0)
                    conn, addr = self.server_socket.accept()
                    conn.settimeout(None)
                except socket.timeout:
                    continue 
                except OSError as e: 
                    if GameServer._shutdown_acceptor_loop:
                        logger.info("ClientAcceptor: Accept loop terminating due to shutdown signal.")
                    else:
                        logger.error(f"ClientAcceptor: Error accepting connection: {e}")
                    break 
                
                if GameServer._shutdown_acceptor_loop: break

                try:
                    conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    client_ip, client_port = addr[0], addr[1]
                    
                    logger.info(f"ClientAcceptor: Accepted connection from {client_ip}:{client_port}")
                    if GameServer.player_manager_instance:
                        GameServer.player_manager_instance.new_player_client(conn, addr)
                    else:
                        logger.error("PlayerManager not initialized. Cannot accept client.")
                        conn.close()
                except socket.error as client_sock_err:
                    logger.error(f"ClientAcceptor: Socket error with {client_ip}:{client_port}: {client_sock_err}")
                    if conn: conn.close()
                except Exception as e_client:
                    logger.error(f"ClientAcceptor: Error handling new client {client_ip}:{client_port}: {e_client}", exc_info=True)
                    if conn: conn.close()
        except Exception as e_thread:
            logger.error(f"ClientAcceptor: Unexpected error in acceptor thread: {e_thread}", exc_info=True)
        finally:
            if self.server_socket:
                try: self.server_socket.close()
                except (socket.error, OSError) as e_sock_close: logger.error(f"ClientAcceptor: Error closing server socket: {e_sock_close}")
            logger.info("Client acceptor thread has finished.")
            GameServer.shutdown_server = True

    def stop_accepting_clients(self):
        logger.info("stop_accepting_clients called.")
        GameServer._shutdown_acceptor_loop = True
        if self.server_socket:
            logger.info("Closing server listening socket...")
            try:
                self.server_socket.close() 
            except (socket.error, OSError) as e_close:
                logger.error(f"Error trying to close server listening socket: {e_close}")
            self.server_socket = None


class GameLogic:
    def __init__(self):
        if GameServer.player_manager_instance is None:
            raise RuntimeError("PlayerManager not initialized. GameLogic cannot be created.")
        logger.info("GameLogic instance created.")

    def process_game_tick(self):
        if GameServer.shutdown_server: return
        if GameServer.player_manager_instance:
            try:
                GameServer.player_manager_instance.process()
            except Exception as e:
                logger.error(f"Error during PlayerManager.process(): {e}", exc_info=True)

    def shutdown(self):
        logger.info("GameLogic shutdown sequence started.")
        if GameServer.player_manager_instance:
            try:
                GameServer.player_manager_instance.destruct()
            except Exception as e:
                logger.error(f"Error during PlayerManager.destruct(): {e}", exc_info=True)
        logger.info("GameLogic shutdown sequence finished.")


def main_server_loop():
    acceptor_thread = GameServer(port=43594)
    acceptor_thread.start()

    wait_start = time.monotonic()
    while GameServer.player_manager_instance is None and not GameServer.shutdown_server:
        if time.monotonic() - wait_start > 5:
             logger.error("PlayerManager failed to initialize in time. Shutting down.")
             GameServer.shutdown_server = True
             break
        time.sleep(0.2)
        if acceptor_thread and not acceptor_thread.is_alive():
            logger.error("Acceptor thread died before PlayerManager could be initialized. Shutting down.")
            GameServer.shutdown_server = True; break
                
    if GameServer.shutdown_server:
        logger.critical("Failed to initialize PlayerManager. Server cannot start.")
        if acceptor_thread and acceptor_thread.is_alive():
            acceptor_thread.stop_accepting_clients(); acceptor_thread.join(timeout=2.0)
        return

    import definition_manager as definitions

    Item.initialize_item_definitions()
    game_logic_handler = GameLogic()
    
    logger.info("Main game loop started. Press Ctrl+C to shut down.")
    try:
        while not GameServer.shutdown_server:
            start = time.monotonic()
            game_logic_handler.process_game_tick()
            elapsed_ms = (time.monotonic() - start)*1000
            sleep_ms = GameServer.CYCLE_TIME_MS - elapsed_ms
            if sleep_ms < 0: sleep_ms = 5
            if GameServer.shutdown_server: break
            time.sleep(sleep_ms/1000.0)
    except KeyboardInterrupt:
        logger.info("\nKeyboardInterrupt received. Initiating server shutdown...")
    except Exception as e_main:
        logger.critical(f"Critical error in main_server_loop: {e_main}", exc_info=True)
    finally:
        GameServer.shutdown_server = True 
        logger.info("Server shutting down main loop...")

        if acceptor_thread:
            logger.info("Signaling client acceptor thread to stop...")
            acceptor_thread.stop_accepting_clients()
            if acceptor_thread.is_alive(): acceptor_thread.join(timeout=2.0)
            if acceptor_thread.is_alive(): logger.warning("Client acceptor thread did not shut down cleanly.")
            else: logger.info("Client acceptor thread shut down.")

        if 'game_logic_handler' in locals():
            game_logic_handler.shutdown()
            
        logger.info("GameServer shutdown complete.")


if __name__ == "__main__":
    if sys.version_info < (3, 8):
        logger.critical("Python 3.8 or newer is recommended for this server.")
    main_server_loop()
