// Instruction memory model with random backpressure and variable latency.
//
// ready is pseudo-random (LFSR), so the fetch unit really has to wait
// sometimes. Each accepted request is answered with a single rvalid beat
// 2 to 5 cycles later. The program loops: address 47 branches back to 0.
//
// Bug switches:
//   BUG_SLOW_MEM  every 50th request takes 15 cycles (latency violation)
//   BUG_DEADLOCK  stops accepting requests after 300 (hang)
//   BUG_X_DATA    returns X for address 33 (uninitialized memory)
//   BUG_GLITCH    puts a 1 ns runt pulse on ready in the middle of a cycle

`timescale 1ns/1ps

module imem_model #(
    parameter AW = 12
) (
    input  wire          clk,
    input  wire          rst_n,
    input  wire          valid,
    output wire          ready,
    input  wire [AW-1:0] addr,
    output reg           rvalid,
    output reg  [15:0]   rdata
);

    reg [15:0]   lfsr;
    reg          ready_q;
    reg          busy;
    reg [4:0]    countdown;
    reg [AW-1:0] req_addr;
    integer      accepted;

    function [15:0] rom(input [AW-1:0] a);
        begin
            if (a == 12'd47)
                rom = 16'h8000;                 // branch to 0
`ifdef BUG_X_DATA
            else if (a == 12'd33)
                rom = 16'hxxxx;
`endif
            else
                rom = {4'h0, a ^ 12'h0a5};
        end
    endfunction

    always @(posedge clk) begin
        if (!rst_n) begin
            lfsr      <= 16'hace1;
            ready_q   <= 1'b0;
            busy      <= 1'b0;
            countdown <= 5'd0;
            req_addr  <= {AW{1'b0}};
            rvalid    <= 1'b0;
            rdata     <= 16'd0;
            accepted  <= 0;
        end else begin
            lfsr   <= {lfsr[14:0], lfsr[15] ^ lfsr[13] ^ lfsr[12] ^ lfsr[10]};
            rvalid <= 1'b0;
            // Idle memory is ready about 3 cycles out of 4.
            ready_q <= !busy && (lfsr[1:0] != 2'b00);
`ifdef BUG_DEADLOCK
            if (accepted >= 300) ready_q <= 1'b0;
`endif
            if (valid && ready) begin
                busy      <= 1'b1;
                ready_q   <= 1'b0;
                req_addr  <= addr;
                accepted  <= accepted + 1;
                countdown <= 5'd1 + lfsr[3:2];
`ifdef BUG_SLOW_MEM
                if (accepted % 50 == 49) countdown <= 5'd14;
`endif
            end else if (busy) begin
                if (countdown == 5'd1) begin
                    rvalid <= 1'b1;
                    rdata  <= rom(req_addr);
                    busy   <= 1'b0;
                end
                countdown <= countdown - 5'd1;
            end
        end
    end

    reg glitch = 1'b0;
    assign ready = ready_q ^ glitch;

`ifdef BUG_GLITCH
    // A runt pulse between clock edges: invisible to edge sampling, but it
    // is exactly the kind of thing that breaks a real async boundary.
    always @(posedge clk) begin
        if (accepted == 100 && !glitch) begin
            #2 glitch = 1'b1;
            #1 glitch = 1'b0;
        end
    end
`endif

endmodule
