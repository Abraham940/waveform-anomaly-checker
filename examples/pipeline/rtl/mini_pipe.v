// mini_pipe: a small fetch / execute / writeback pipeline used to demo wavecheck.
//
// Fetch talks to instruction memory over two channels:
//   request  : imem_valid / imem_ready / imem_addr   (valid/ready handshake)
//   response : imem_rvalid / imem_rdata              (one beat, some cycles later)
//
// Instruction format (16 bit):
//   [15]    branch flag. 1 = jump to [11:0]
//   [11:0]  immediate. Non-branch instructions add it to an accumulator
//
// Bug switches (compile with -D<NAME>) inject real protocol mistakes so the
// regression can prove wavecheck catches each one:
//   BUG_DROP_VALID   fetch gives up on a request if ready takes too long
//   BUG_ADDR_CHANGE  fetch changes imem_addr while still waiting for ready
//   BUG_DOUBLE_WB    writeback strobe sometimes stays high for two cycles

`timescale 1ns/1ps

module mini_pipe #(
    parameter AW = 12
) (
    input  wire          clk,
    input  wire          rst_n,

    output reg           imem_valid,
    input  wire          imem_ready,
    output reg  [AW-1:0] imem_addr,

    input  wire          imem_rvalid,
    input  wire [15:0]   imem_rdata,

    output wire          stall,
    output reg  [AW-1:0] pc,
    output reg           wb_valid,
    output reg  [15:0]   wb_data,
    output reg  [15:0]   retired
);

    localparam F_REQ  = 1'b0;   // raising / holding a request
    localparam F_WAIT = 1'b1;   // request accepted, waiting for the response

    reg        fstate;
    reg [3:0]  wait_cnt;        // cycles spent waiting for imem_ready

    wire resp      = imem_rvalid && (fstate == F_WAIT);
    wire is_branch = imem_rdata[15];

    // Front end is stalled while a fetch is in flight or blocked on ready.
    assign stall = (fstate == F_WAIT) || (imem_valid && !imem_ready);

    // ------------------------------------------------------------------
    // Fetch
    // ------------------------------------------------------------------
    always @(posedge clk) begin
        if (!rst_n) begin
            fstate     <= F_REQ;
            imem_valid <= 1'b0;
            imem_addr  <= {AW{1'b0}};
            pc         <= {AW{1'b0}};
            wait_cnt   <= 4'd0;
        end else begin
            case (fstate)
            F_REQ: begin
                if (!imem_valid) begin
                    imem_valid <= 1'b1;
                    imem_addr  <= pc;
                    wait_cnt   <= 4'd0;
                end else if (imem_ready) begin
                    imem_valid <= 1'b0;          // handshake done
                    fstate     <= F_WAIT;
                end else begin
                    wait_cnt <= wait_cnt + 4'd1;
`ifdef BUG_DROP_VALID
                    // Wrong: a valid/ready master may not withdraw a request.
                    if (wait_cnt == 4'd2) imem_valid <= 1'b0;
`endif
`ifdef BUG_ADDR_CHANGE
                    // Wrong: payload must hold until the transfer happens.
                    if (wait_cnt == 4'd1) imem_addr <= pc + 1'b1;
`endif
                end
            end
            F_WAIT: begin
                if (imem_rvalid) begin
                    pc     <= is_branch ? imem_rdata[AW-1:0] : pc + 1'b1;
                    fstate <= F_REQ;
                end
            end
            endcase
        end
    end

    // ------------------------------------------------------------------
    // Execute and writeback
    // ------------------------------------------------------------------
    reg        ex_valid;
    reg [15:0] ex_instr;
    reg [15:0] acc;
    reg        wb_extra;
    wire [15:0] ex_result = ex_instr[15] ? acc : acc + {4'b0, ex_instr[11:0]};

    always @(posedge clk) begin
        if (!rst_n) begin
            ex_valid <= 1'b0;
            ex_instr <= 16'd0;
            acc      <= 16'd0;
            wb_valid <= 1'b0;
            wb_extra <= 1'b0;
            wb_data  <= 16'd0;
            retired  <= 16'd0;
        end else begin
            ex_valid <= resp;
            if (resp) ex_instr <= imem_rdata;

`ifdef BUG_DOUBLE_WB
            // Wrong: every 8th instruction keeps the strobe up one extra cycle,
            // so the consumer would count that writeback twice.
            wb_extra <= ex_valid && (retired[2:0] == 3'd6);
            wb_valid <= ex_valid || wb_extra;
`else
            wb_valid <= ex_valid;
`endif
            if (ex_valid) begin
                acc     <= ex_result;
                wb_data <= ex_result;
                retired <= retired + 16'd1;
            end
        end
    end

endmodule
